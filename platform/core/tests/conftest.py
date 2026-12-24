import os
import secrets

import pytest

os.environ.setdefault("CORE_ENV", "test")
os.environ.setdefault("CORE_SECRET_KEY", secrets.token_urlsafe(48))


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"
