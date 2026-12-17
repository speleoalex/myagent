"""One agent turn, one module per part of it.

``AgentExecutor`` (``app/engine/executor.py``) runs the turn; what each part of
the turn does lives here:

- ``history``: the conversation history, what of it fits and what is
  dialogue.
- ``state``: ``TurnState`` and ``ModelReply``, what one turn carries from phase
  to phase.
"""
