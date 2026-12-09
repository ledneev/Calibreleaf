"""Nominal budget, durable POST authorizations and fenced settlement."""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

TENANT = "org_id = nullif(current_setting('app.org_id', true),'')::uuid"
USER = "nullif(current_setting('app.user_id', true),'')::uuid"
COLUMNS = """org_id, kind, subtype, amount_usd, actor_user_id, pool_operation_id,
    pool_revision, reservation_id, experiment_id, cell_id, snapshot, result_id, generation,
    result_status, basis, input_tokens, output_tokens, cached_input_tokens, reasoning_tokens"""
RESULT_COLUMNS = {
    "row_estimate_usd": "numeric(24,12)",
    "estimated_input_tokens": "integer",
    "cost_usd": "numeric(24,12)",
    "cost_basis": "varchar",
    "cached_input_tokens": "integer",
    "reasoning_tokens": "integer",
    "key_id_used": "uuid",
    "key_revision_used": "integer",
    "network_retries": "integer CHECK(network_retries BETWEEN 0 AND 3)",
    "refusal_retries": "integer CHECK(refusal_retries BETWEEN 0 AND 5)",
    "wait_seconds": "integer CHECK(wait_seconds BETWEEN 0 AND 600)",
    "next_attempt_at": "timestamptz",
    "http_status": "integer",
    "empty_truncated": "boolean",
    "timings": "jsonb",
}
OLD_CELL = (
    "'job_attempts_exhausted','model_unavailable','provider_limit_wait_too_long',"
    "'request_refused_by_provider'"
)
OLD_RESULT = "'provider_unavailable','rate_limited','request_refused_by_provider'"
CELL_ERRORS = (
    "'budget_exhausted','cap_exhausted','provider_key_unavailable','rate_limit_daily_exhausted'"
)
ROW_ERRORS = (
    "'retry_exhausted','provider_unreachable','outcome_unknown','request_rejected',"
    "'provider_response_invalid','provider_key_rejected','model_unavailable','unexpected_redirect','invalid_request','provider_capacity'"
)


def error_check(table: str, values: str) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT ck_{table}_error_code")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT ck_{table}_error_code CHECK(error_code IN ({values}))"
    )


def upgrade() -> None:
    op.execute("""CREATE TABLE budget_pools (
        org_id uuid PRIMARY KEY REFERENCES organizations(id) ON DELETE RESTRICT,
        created_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("""CREATE TABLE budget_ledger (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        org_id uuid NOT NULL REFERENCES budget_pools(org_id) ON DELETE RESTRICT,
        created_at timestamptz NOT NULL DEFAULT now(),
        kind varchar NOT NULL, subtype varchar, amount_usd numeric(24,12) NOT NULL
            CHECK(amount_usd >= 0 AND amount_usd < 'Infinity'::numeric),
        actor_user_id uuid, pool_operation_id uuid, pool_revision integer,
        reservation_id uuid, experiment_id uuid, cell_id uuid,
        original_id uuid GENERATED ALWAYS AS
            (CASE WHEN kind='reserve' AND subtype='original' THEN id END) STORED,
        snapshot jsonb, result_id uuid, generation integer, basis varchar, result_status varchar,
        input_tokens integer, output_tokens integer, cached_input_tokens integer,
            reasoning_tokens integer,
        CONSTRAINT uq_budget_ledger_org_id UNIQUE (org_id,original_id,experiment_id,cell_id),
        CONSTRAINT uq_budget_operation UNIQUE(org_id,pool_operation_id),
        CONSTRAINT uq_budget_revision UNIQUE(org_id,pool_revision),
        CONSTRAINT fk_budget_child_original FOREIGN KEY(org_id,reservation_id,experiment_id,cell_id)
            REFERENCES budget_ledger(org_id,original_id,experiment_id,cell_id),
        CHECK (((kind='pool_set' AND actor_user_id IS NOT NULL AND pool_operation_id IS NOT NULL
                AND pool_revision > 0 AND reservation_id IS NULL AND experiment_id IS NULL
                    AND cell_id IS NULL)
            OR (kind IN ('reserve','actual','release') AND pool_operation_id IS NULL AND
                pool_revision IS NULL
                AND reservation_id IS NOT NULL AND experiment_id IS NOT NULL AND cell_id IS
                    NOT NULL)) IS TRUE),
        CHECK ((CASE kind WHEN 'reserve' THEN
            (subtype='original' AND id=reservation_id AND actor_user_id IS NOT NULL AND
                jsonb_typeof(snapshot)='object')
            OR (subtype='overrun' AND amount_usd>0 AND actor_user_id IS NULL AND snapshot IS NULL)
            ELSE subtype IS NULL AND snapshot IS NULL END) IS TRUE),
        CHECK ((CASE WHEN kind='actual' THEN result_id IS NOT NULL AND generation BETWEEN 1 AND 9
            AND result_status IN ('succeeded','failed','unknown') AND actor_user_id IS NULL
                AND basis IN ('measured','estimated') AND input_tokens >= 0
            AND output_tokens >= 0 AND (cached_input_tokens IS NULL OR cached_input_tokens
                BETWEEN 0 AND input_tokens)
            AND (reasoning_tokens IS NULL OR reasoning_tokens BETWEEN 0 AND output_tokens)
            ELSE result_id IS NULL AND result_status IS NULL AND generation IS NULL AND basis
                IS NULL AND input_tokens IS NULL
                AND output_tokens IS NULL AND cached_input_tokens IS NULL AND
                    reasoning_tokens IS NULL END) IS TRUE))""")
    for name, keys, clause in (
        ("original", "experiment_id", "subtype='original'"),
        ("overrun", "reservation_id", "subtype='overrun'"),
        ("release", "reservation_id", "kind='release'"),
        ("actual", "reservation_id,result_id", "kind='actual'"),
    ):
        op.execute(
            f"CREATE UNIQUE INDEX uq_budget_{name} ON budget_ledger(org_id,{keys}) WHERE {clause}"
        )
    op.execute("CREATE INDEX ix_budget_reservation ON budget_ledger(org_id,reservation_id)")
    op.execute("""ALTER TABLE experiment_cells ADD reservation_id uuid, ADD snapshot jsonb,
        ADD reserved_usd numeric(24,12),
        ADD CONSTRAINT ck_cell_snapshot CHECK ((reservation_id IS NULL AND snapshot IS NULL
            AND reserved_usd IS NULL)
            OR (reservation_id IS NOT NULL AND provider='groq' AND snapshot IS NOT NULL AND
                reserved_usd IS NOT NULL
                AND reserved_usd >= 0 AND reserved_usd < 'Infinity'::numeric)),
        ADD CONSTRAINT fk_cell_original FOREIGN KEY(org_id,reservation_id,experiment_id,id)
            REFERENCES budget_ledger(org_id,original_id,experiment_id,cell_id) DEFERRABLE
                INITIALLY DEFERRED""")
    for column, sql_type in RESULT_COLUMNS.items():
        op.execute(f"ALTER TABLE results ADD {column} {sql_type}")
    op.execute("""ALTER TABLE results ADD CONSTRAINT ck_result_finance CHECK (
        row_estimate_usd IS NULL OR (row_estimate_usd >= 0 AND row_estimate_usd <
            'Infinity'::numeric
        AND estimated_input_tokens IS NOT NULL AND estimated_input_tokens >= 0 AND attempts
            BETWEEN 0 AND 9)),
        ADD CONSTRAINT ck_result_cost CHECK ((cost_basis IS NULL AND cost_usd IS NULL)
          OR (cost_basis IS NOT NULL AND cost_basis IN ('estimated','measured','zero') AND
              cost_usd IS NOT NULL
            AND cost_usd >= 0 AND cost_usd < 'Infinity'::numeric AND row_estimate_usd IS NOT NULL
            AND (cost_basis <> 'estimated' OR cost_usd=row_estimate_usd)
            AND (cost_basis <> 'zero' OR cost_usd=0)))""")
    op.execute(
        "CREATE UNIQUE INDEX uq_results_one_priced_running ON results(org_id,cell_id) WHERE "
        "status='running' AND row_estimate_usd IS NOT NULL"
    )
    error_check("experiment_cells", OLD_CELL + "," + CELL_ERRORS)
    error_check("results", OLD_RESULT + "," + ROW_ERRORS)
    for table in ("budget_pools", "budget_ledger"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC, benchpress_app, benchpress_worker")
        op.execute(f"CREATE POLICY tenant_read ON {table} FOR SELECT USING ({TENANT})")
    member = (
        f"EXISTS (SELECT 1 FROM memberships m WHERE m.org_id=budget_ledger.org_id AND "
        f"m.user_id={USER}"
    )
    manager = member + " AND m.role IN ('owner','admin'))"
    op.execute(f"""CREATE POLICY pool_create ON budget_pools FOR INSERT TO benchpress_app WITH CHECK
        ({TENANT} AND {manager.replace("budget_ledger.", "budget_pools.")})""")
    op.execute(
        f"CREATE POLICY pool_lock ON budget_pools FOR UPDATE TO benchpress_app USING "
        f"({TENANT}) WITH CHECK(false)"
    )
    op.execute("GRANT SELECT, INSERT(org_id), UPDATE(created_at) ON budget_pools TO benchpress_app")
    op.execute("GRANT SELECT ON budget_ledger TO benchpress_app,benchpress_worker")
    op.execute(f"GRANT INSERT(id,{COLUMNS}) ON budget_ledger TO benchpress_app")
    op.execute(
        "GRANT INSERT(org_id,kind,subtype,amount_usd,reservation_id,experiment_id,cell_id,"
        "result_id,generation,result_status,basis,input_tokens,output_tokens,"
        "cached_input_tokens,reasoning_tokens) ON budget_ledger TO benchpress_worker"
    )

    live_cell = """SELECT 1 FROM experiment_cells c JOIN experiments e
        ON e.org_id=c.org_id AND e.id=c.experiment_id
        WHERE c.org_id=budget_ledger.org_id AND c.experiment_id=budget_ledger.experiment_id
        AND c.id=budget_ledger.cell_id AND c.reservation_id=budget_ledger.reservation_id"""
    op.execute(f"""CREATE POLICY app_append ON budget_ledger FOR INSERT TO benchpress_app WITH CHECK
        ({TENANT} AND actor_user_id={USER} AND {member}) AND (
          (kind='pool_set' AND {manager})
          OR (subtype='original' AND EXISTS ({live_cell} AND c.status='queued' AND e.status='queued'
            AND e.created_by={USER} AND c.snapshot=budget_ledger.snapshot AND
                c.reserved_usd=amount_usd))
          OR (kind='release' AND EXISTS ({live_cell} AND e.status='queued' AND c.status='queued'
            AND (e.created_by={USER} OR {manager}) AND c.reserved_usd=amount_usd
            AND NOT EXISTS (SELECT 1 FROM results r WHERE r.org_id=c.org_id AND r.cell_id=c.id AND
              (r.attempts<>0 OR r.cost_basis IN ('estimated','measured') OR r.status IN
                  ('running','unknown','succeeded')))
            AND NOT EXISTS (SELECT 1 FROM budget_ledger a WHERE a.org_id=c.org_id AND
                a.reservation_id=c.reservation_id AND a.kind='actual')))))""")
    op.execute(f"""CREATE POLICY worker_append ON budget_ledger FOR INSERT TO
        benchpress_worker WITH CHECK
        ({TENANT} AND actor_user_id IS NULL AND EXISTS ({live_cell} AND EXISTS (
            SELECT 1 FROM job_queue j WHERE j.org_id=c.org_id AND j.cell_id=c.id AND
                j.state='running'
            AND j.id=nullif(current_setting('app.claim_id',true),'')::uuid
            AND j.claim_token=nullif(current_setting('app.claim_token',true),'')::bigint AND
                j.lease_until>clock_timestamp())
        AND NOT EXISTS (SELECT FROM budget_ledger closed WHERE closed.org_id=c.org_id
            AND closed.reservation_id=c.reservation_id AND closed.kind='release')
        AND ((kind='actual' AND EXISTS (SELECT 1 FROM results r WHERE r.org_id=c.org_id AND
            r.cell_id=c.id
            AND r.id=budget_ledger.result_id AND r.attempts=generation AND r.cost_basis=basis
                AND r.cost_usd=amount_usd
            AND r.status=budget_ledger.result_status AND r.dataset_id=e.dataset_id AND
            (budget_ledger.input_tokens,budget_ledger.output_tokens,budget_ledger.cached_input_tokens,budget_ledger.reasoning_tokens)
            IS NOT DISTINCT FROM (CASE WHEN basis='estimated' THEN r.estimated_input_tokens
                ELSE r.input_tokens END,
                CASE WHEN basis='estimated' THEN c.max_output_tokens ELSE r.output_tokens END,
                    r.cached_input_tokens,r.reasoning_tokens)))
        OR (c.status IN ('cancelled','failed','completed','completed_with_errors') AND
            e.status=c.status
            AND NOT EXISTS(SELECT 1 FROM budget_ledger l WHERE l.org_id=c.org_id AND
                l.reservation_id=c.reservation_id AND l.kind='release')
            AND NOT EXISTS(SELECT 1 FROM results r WHERE r.org_id=c.org_id AND r.cell_id=c.id AND
               (r.status IN ('pending','running') OR (r.cost_basis IN ('measured',
                   'estimated') AND NOT EXISTS
                  (SELECT 1 FROM budget_ledger a WHERE a.org_id=c.org_id AND
                      a.reservation_id=c.reservation_id AND a.result_id=r.id
                      AND (a.generation,a.result_status,a.basis,a.amount_usd) =
                          (r.attempts,r.status,r.cost_basis,r.cost_usd)
                      AND (a.input_tokens,a.output_tokens,a.cached_input_tokens,a.reasoning_tokens)
                          IS NOT DISTINCT FROM
                          (CASE WHEN r.cost_basis='estimated' THEN r.estimated_input_tokens ELSE
                               r.input_tokens END, CASE WHEN r.cost_basis='estimated' THEN
                               c.max_output_tokens ELSE r.output_tokens END,
                           r.cached_input_tokens,r.reasoning_tokens)))))
            AND EXISTS (SELECT 1 FROM (SELECT coalesce(sum(amount_usd) FILTER(WHERE
                kind='actual'),0) spent,
                coalesce(sum(amount_usd) FILTER(WHERE subtype='overrun'),0) adjustment FROM
                    budget_ledger a
                WHERE a.org_id=c.org_id AND a.reservation_id=c.reservation_id) sums WHERE
                (budget_ledger.subtype='overrun' AND budget_ledger.amount_usd=spent-c.reserved_usd)
                OR (budget_ledger.kind='release' AND
                    budget_ledger.amount_usd=c.reserved_usd+adjustment-spent))))))""")
    # A priced running row always participates in the single-inflight unique index.
    op.execute("""CREATE POLICY priced_result_update ON results AS RESTRICTIVE
        FOR UPDATE TO benchpress_worker USING (NOT EXISTS (
            SELECT 1 FROM experiment_cells c JOIN budget_ledger a
              ON a.org_id=c.org_id AND a.reservation_id=c.reservation_id
            WHERE c.org_id=results.org_id AND c.id=results.cell_id
              AND a.kind='actual' AND a.result_id=results.id)) WITH CHECK (
        NOT EXISTS (SELECT FROM experiment_cells c WHERE c.org_id=results.org_id
            AND c.id=results.cell_id AND c.reservation_id IS NOT NULL)
        OR ((status<>'running' OR row_estimate_usd IS NOT NULL)
            AND (status<>'unknown' OR (attempts>0 AND cost_basis IN ('measured','estimated')))))""")
    op.execute("""CREATE POLICY priced_result_insert ON results AS RESTRICTIVE
        FOR INSERT TO benchpress_worker WITH CHECK (
        NOT EXISTS (SELECT FROM experiment_cells c WHERE c.org_id=results.org_id
            AND c.id=results.cell_id AND c.reservation_id IS NOT NULL)
        OR (status='pending' AND attempts=0 AND row_estimate_usd IS NULL AND cost_basis IS NULL
            AND key_id_used IS NULL AND key_revision_used IS NULL))""")
    op.execute(f"GRANT UPDATE({','.join(RESULT_COLUMNS)}) ON results TO benchpress_worker")
    op.execute("GRANT SELECT(last_used_at) ON provider_keys TO benchpress_worker")
    op.execute(
        f"ALTER POLICY provider_key_events_worker_insert ON provider_key_events WITH CHECK "
        f"({TENANT} AND actor_user_id IS NULL AND event IN ('verified','marked_invalid'))"
    )
    # Removing a single input item would cascade to an authorized result before settlement.
    op.execute("REVOKE DELETE ON dataset_items FROM benchpress_app")
    op.execute("GRANT DELETE ON experiments TO benchpress_app")
    op.execute(f"""CREATE POLICY terminal_delete ON experiments AS RESTRICTIVE FOR DELETE TO
        benchpress_app
        USING (status IN ('cancelled','completed','completed_with_errors','failed') AND
        EXISTS(SELECT 1 FROM memberships m WHERE m.org_id=experiments.org_id AND m.user_id={USER}
            AND (m.role IN ('admin','owner') OR experiments.created_by=m.user_id)))""")
    op.execute("""CREATE FUNCTION public.guard_cell_delete() RETURNS trigger LANGUAGE plpgsql
        SECURITY INVOKER SET search_path=pg_catalog AS $$
        BEGIN
          IF OLD.status IN ('queued','running') OR (OLD.reservation_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM public.budget_ledger l WHERE l.org_id=OLD.org_id AND
                l.reservation_id=OLD.reservation_id
            AND l.cell_id=OLD.id AND l.kind='release')) THEN
            RAISE EXCEPTION 'experiment is active' USING ERRCODE='23514',
                CONSTRAINT='experiment_open';
          END IF;
          RETURN OLD;
        END $$""")
    op.execute("REVOKE ALL ON FUNCTION public.guard_cell_delete() FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER guard_cell_delete BEFORE DELETE ON experiment_cells FOR EACH ROW "
        "EXECUTE FUNCTION public.guard_cell_delete()"
    )


def downgrade() -> None:
    # Constraint validation scans the whole relation, including rows hidden by FORCE RLS.
    # DDL holds ACCESS EXCLUSIVE until commit, including the empty-check/drop interval.
    op.execute(
        "LOCK TABLE budget_pools, budget_ledger, experiment_cells, results IN ACCESS EXCLUSIVE MODE"
    )
    for table in ("budget_pools", "budget_ledger"):
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT preserve_financial_history CHECK(false)")
    op.execute(
        "ALTER TABLE experiment_cells ADD CHECK(reservation_id IS NULL "
        "AND snapshot IS NULL AND reserved_usd IS NULL)"
    )
    legacy = " AND ".join(f"{col} IS NULL" for col in RESULT_COLUMNS)
    op.execute(f"ALTER TABLE results ADD CHECK({legacy})")
    op.execute("DROP POLICY priced_result_update ON results")
    op.execute("DROP POLICY priced_result_insert ON results")
    op.execute("DROP POLICY worker_append ON budget_ledger")
    op.execute("DROP POLICY app_append ON budget_ledger")
    op.execute("DROP TRIGGER guard_cell_delete ON experiment_cells")
    op.execute("DROP FUNCTION public.guard_cell_delete()")
    op.execute("DROP POLICY terminal_delete ON experiments")
    op.execute("REVOKE DELETE ON experiments FROM benchpress_app")
    op.execute("GRANT DELETE ON dataset_items TO benchpress_app")
    op.execute(
        f"ALTER POLICY provider_key_events_worker_insert ON provider_key_events WITH CHECK "
        f"({TENANT} AND actor_user_id IS NULL)"
    )
    op.execute("REVOKE SELECT(last_used_at) ON provider_keys FROM benchpress_worker")
    error_check("results", OLD_RESULT)
    error_check("experiment_cells", OLD_CELL)
    op.execute("DROP INDEX uq_results_one_priced_running")
    for col in RESULT_COLUMNS:
        op.execute(f"ALTER TABLE results DROP COLUMN {col}")
    op.execute("ALTER TABLE experiment_cells DROP reservation_id, DROP snapshot, DROP reserved_usd")
    op.execute("DROP TABLE budget_ledger")
    op.execute("DROP TABLE budget_pools")
