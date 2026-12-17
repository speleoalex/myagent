"""The sentinel that means "keep the stored secret" on a write.

Stored secrets (model API keys, MCP bearer/env/headers values, tool settings,
channel tokens) are returned AS THEY ARE: the user must always be able to see
a key they saved (2026-12-17), and the form keeps it covered until the eye is
pressed. Until then GET answered with this mask instead, so a page loaded
before that, or a script written against it, may still send the mask back: on
a write it keeps the stored value, and is never stored itself. The models, MCP
and tool-settings routes and the connectors plugin all apply that one rule.
"""

SECRET_MASK = "********"
