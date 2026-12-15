"""Společné fixtures. Konfigurace přes env se musí nastavit před importem aplikace."""
import os

os.environ["ADMIN_PASSWORD"] = "test-admin-heslo"
os.environ["ALLOWED_ORIGINS"] = "*"
os.environ["RATE_LIMIT_PER_SECOND"] = "1000"
os.environ["LOG_LEVEL"] = "WARNING"
# Bez časovačů a okna pro Nené - testy, které je potřebují, si je zapnou
os.environ["TURN_TIMEOUT_SECONDS"] = "0"
os.environ["NOPE_WINDOW_SECONDS"] = "0"
# Boti v reálném čase "přemýšlí" hodinu, takže je časovač na pozadí nerozhýbe;
# testy je posunou ručně (bot_step)
os.environ["BOT_THINK_SECONDS"] = "3600"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import main, state  # noqa: E402
from app.security import RateLimiter  # noqa: E402


@pytest.fixture(autouse=True)
def reset_state(monkeypatch):
    """Každý test začíná s prázdným serverem (stav je v paměti modulu)."""
    state.reset()
    monkeypatch.setattr(state, "rate_limiter", RateLimiter(1000))
    yield
    state.reset()


@pytest.fixture
def client():
    # `with` je nutné: všechna spojení pak sdílí jednu event loop. Bez něj má
    # každé WebSocket spojení vlastní smyčku a zprávy mezi hráči se ztrácí.
    with TestClient(main.app) as test_client:
        yield test_client
