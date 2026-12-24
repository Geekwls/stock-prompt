"""
pytest session hook.

Delegates STOCK_PROMPT_HOME isolation to tests/__init__.py so the setup lives
in a single place for both unittest and pytest runs.
"""

import tests  # noqa: F401
