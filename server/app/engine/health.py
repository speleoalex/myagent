"""What is wrong with this install right now: read by the self-check of an
agent (autonomy.introspection_state) and by Settings (GET /api/system/problems).

Empty when nothing is wrong, so a healthy install adds no text to the
self-check. The tasks of the agent are not here: introspection_state lists
them itself, and the Tasks page shows them.
"""
from __future__ import annotations

from app import config, restore_points
from app.engine import default_model, pii_detect

# Failures in a row before a tool counts as broken: one failure is often the
# model's arguments, three in a row rarely are.
FAILING_AFTER = 3


async def report(models_store, tool_registry) -> dict:
    """``model``: why the default model is not the one configured (it falls
    back, or nothing answers), None when it is. ``tools``: the tools failing
    FAILING_AFTER times in a row or more. ``privacy``: why the detector of
    the privacy masking failed last time, None when it works."""
    try:
        _cfg, model = await default_model.resolve_default(
            models_store, config.settings.default_model_id)
    except ValueError as e:
        model = str(e)
    return {"model": model, "privacy": pii_detect.problem(),
            "tools": [{"tool": tid, "count": count, "error": error}
                      for tid, count, error in tool_registry.failing(FAILING_AFTER)]}


async def problem_lines(models_store, tool_registry, since: str) -> list[str]:
    """The report as the model reads it, plus the code going back on its own
    after ``since`` (a stored timestamp: the self-check's previous run)."""
    found = await report(models_store, tool_registry)
    lines = [f"- default model: {found['model']}"] if found["model"] else []
    if found["privacy"]:
        lines.append(f"- privacy masking detector: {found['privacy']}")
    lines += [f"- tool '{t['tool']}' failed {t['count']} times in a row. Last error: {t['error']}"
              for t in found["tools"]]
    last = restore_points.trial_status()["last_rollback"]
    # Undone by the user is the user's own choice, nothing to look into.
    if last and last["at"] > since and last.get("cause") != "undone":
        lines.append(f"- the code went back to restore point {last.get('point', '')} "
                     f"at {last['at']}: {last.get('reason', '')}")
    return lines
