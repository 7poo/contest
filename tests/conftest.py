"""Shared test setup.

``fintwin.app`` builds a module-level app from the environment at import time.
Tests must never reach a real LLM provider, so the LLM switch is cleared before
any test module imports the app. Tests that exercise the fallback pass a fake
interpreter to ``create_app(intent_interpreter=...)``.
"""

import os

os.environ.pop("FINTWIN_LLM_ENABLED", None)
