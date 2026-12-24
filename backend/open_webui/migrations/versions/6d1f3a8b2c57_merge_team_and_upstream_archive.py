"""Merge the team branch with upstream's archived users, note links, canvas, artifact, pin and nonce migrations.

The two branches touch disjoint tables (quota_plan here; user, auth, note_link, note_history, canvas,
artifact, artifact_history, resource_pin, pinned_note and nonce there), so either order is valid.
"""

revision = '6d1f3a8b2c57'
down_revision = ('f1c8d2e4a6b9', 'a8c3e5f2d917')
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
