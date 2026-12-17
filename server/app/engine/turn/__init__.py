"""One agent turn, one module per part of it.

``AgentExecutor`` (``app/engine/executor.py``) runs the turn; what each part of
the turn does lives here:

- ``state``: ``TurnState`` and ``ModelReply``, what one turn carries from phase
  to phase.
"""
