"""Owner-side compatibility imports for the shared native runtime checks.

The root runner and staged worker use their existing immutable profile copy.
"""
from ops.runner.native_systemd import (
    mistral_tree_digest as tree_digest,
    mistral_state_identity as state_identity,
)
