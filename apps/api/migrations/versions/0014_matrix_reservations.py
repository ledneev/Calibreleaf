"""Reserve and settle each cell without reusing a deleted experiment's identity."""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

TENANT = "org_id = nullif(current_setting('app.org_id', true),'')::uuid"
USER = "nullif(current_setting('app.user_id', true),'')::uuid"

# All originals must precede the first release, and must belong to this live launch.
FRESH = """AND NOT EXISTS (
    SELECT FROM budget_ledger prior
    WHERE prior.org_id=budget_ledger.org_id AND prior.experiment_id=budget_ledger.experiment_id
    AND prior.subtype='original' AND (
        NOT EXISTS (SELECT FROM experiment_cells sibling
            WHERE sibling.org_id=prior.org_id AND sibling.experiment_id=prior.experiment_id
            AND sibling.id=prior.cell_id AND sibling.reservation_id=prior.id)
        OR EXISTS (SELECT FROM budget_ledger closed WHERE closed.org_id=prior.org_id
            AND closed.reservation_id=prior.id AND closed.kind='release')))"""

# Check the visible parent after the worker advances its own cell, including the last
# settlement of a run with different terminal outcomes. Keep 0012's financial checks.
PARENT = """(SELECT CASE
    WHEN bool_or(s.status IN ('queued','running')) THEN
        e.status='cancelling' OR (e.status='running' AND NOT bool_or(s.status='cancelled'))
    WHEN bool_and(s.status='completed') THEN e.status='completed'
    WHEN bool_and(s.status='failed') THEN e.status='failed'
    WHEN bool_or(s.status='cancelled') THEN e.status='cancelled'
    ELSE e.status='completed_with_errors' END
    FROM experiment_cells s WHERE s.org_id=e.org_id AND s.experiment_id=e.id)"""


def _policies(*, matrix: bool) -> None:
    fresh = FRESH if matrix else ""
    parent = PARENT if matrix else "e.status=c.status"
    member = (
        f"EXISTS (SELECT 1 FROM memberships m WHERE m.org_id=budget_ledger.org_id AND "
        f"m.user_id={USER}"
    )
    manager = member + " AND m.role IN ('owner','admin'))"
    live_cell = """SELECT 1 FROM experiment_cells c JOIN experiments e
        ON e.org_id=c.org_id AND e.id=c.experiment_id
        WHERE c.org_id=budget_ledger.org_id AND c.experiment_id=budget_ledger.experiment_id
        AND c.id=budget_ledger.cell_id AND c.reservation_id=budget_ledger.reservation_id"""
    op.execute(f"""ALTER POLICY app_append ON budget_ledger WITH CHECK
        ({TENANT} AND actor_user_id={USER} AND {member}) AND (
          (kind='pool_set' AND {manager})
          OR (subtype='original' {fresh} AND EXISTS ({live_cell}
            AND c.status='queued' AND e.status='queued'
            AND e.created_by={USER} AND c.snapshot=budget_ledger.snapshot AND
                c.reserved_usd=amount_usd))
          OR (kind='release' AND EXISTS ({live_cell} AND e.status='queued' AND c.status='queued'
            AND (e.created_by={USER} OR {manager}) AND c.reserved_usd=amount_usd
            AND NOT EXISTS (SELECT 1 FROM results r WHERE r.org_id=c.org_id AND r.cell_id=c.id AND
              (r.attempts<>0 OR r.cost_basis IN ('estimated','measured') OR r.status IN
                  ('running','unknown','succeeded')))
            AND NOT EXISTS (SELECT 1 FROM budget_ledger a WHERE a.org_id=c.org_id AND
                a.reservation_id=c.reservation_id AND a.kind='actual')))))""")
    op.execute(f"""ALTER POLICY worker_append ON budget_ledger WITH CHECK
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
            {parent}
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


def upgrade() -> None:
    op.execute("""CREATE POLICY unused_experiment_id ON experiments AS RESTRICTIVE
        FOR INSERT TO benchpress_app WITH CHECK (NOT EXISTS (
            SELECT FROM budget_ledger prior WHERE prior.org_id=experiments.org_id
            AND prior.experiment_id=experiments.id AND prior.subtype='original'))""")
    _policies(matrix=True)
    op.execute("""CREATE UNIQUE INDEX uq_budget_original_cell
        ON budget_ledger(org_id,experiment_id,cell_id) WHERE subtype='original'""")
    op.drop_index("uq_budget_original", table_name="budget_ledger")
    op.execute("ALTER INDEX uq_budget_original_cell RENAME TO uq_budget_original")


def downgrade() -> None:
    # DDL checks every tenant under FORCE RLS, even when the owner cannot SELECT
    # their rows. Check both live cells (including fake) and retained financial history.
    op.execute("LOCK TABLE experiments, experiment_cells, budget_ledger IN ACCESS EXCLUSIVE MODE")
    op.execute("""CREATE UNIQUE INDEX require_single_cell
        ON experiment_cells(org_id,experiment_id)""")
    op.execute("""CREATE UNIQUE INDEX require_single_original
        ON budget_ledger(org_id,experiment_id) WHERE subtype='original'""")
    op.drop_index("require_single_cell", table_name="experiment_cells")
    op.drop_index("uq_budget_original", table_name="budget_ledger")
    op.execute("ALTER INDEX require_single_original RENAME TO uq_budget_original")
    _policies(matrix=False)
    op.execute("DROP POLICY unused_experiment_id ON experiments")
