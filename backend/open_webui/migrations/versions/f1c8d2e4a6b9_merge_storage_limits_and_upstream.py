"""Merge the plan storage limits migration with upstream's team, task, automation and API key migrations.

Upstream's chain starts at 5e7a2c9d4b13, which a1e5d3c7f902 already merged; the two branches touch
disjoint tables (quota_plan here; memory, automation, team, task, calendar_event and api_key there),
so either order is valid.
"""

revision = 'f1c8d2e4a6b9'
down_revision = ('e3b9a6c1d742', '3b7e1c9a5f20')
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
