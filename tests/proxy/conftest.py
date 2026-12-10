"""Proxy fixtures: a gateway built from real settings, called in process, with a mocked upstream."""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
import respx
import yaml
from payloads import OPENAI, ClientFactory

from aliasgate.config import Settings, load_settings
from aliasgate.detectors.gliner import EntityModel, load_gliner
from aliasgate.engine import Pseudonymizer
from aliasgate.proxy.app import create_app

type LoadedModels = dict[tuple[str, str | None], EntityModel]


@pytest.fixture(scope="session")
def loaded_models() -> LoadedModels:
    """The ML models loaded so far in this test session, by model id and revision."""
    return {}


@pytest.fixture(autouse=True)
def load_each_model_once(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, loaded_models: LoadedModels
) -> None:
    """In `ml` tests, every gateway built from settings reuses the model loaded by the first one.

    Loading the model from disk is most of the cost of building a gateway with the ML layer.
    Each gateway still builds its own detector, runs its own warm-up and has its own cache.
    Detectors of different gateways do not share a lock, so an `ml` test must not run two
    gateways at the same time.
    """
    if request.node.get_closest_marker("ml") is None:
        return

    def load(model_id: str, revision: str | None) -> EntityModel:
        key = (model_id, revision)
        if key not in loaded_models:
            loaded_models[key] = load_gliner(model_id, revision)
        return loaded_models[key]

    monkeypatch.setattr("aliasgate.factory.load_gliner", load)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Default settings plus a dictionary with Juan Pérez (PERSON) and ACME Corporation (ORG)."""
    (tmp_path / "dictionary.yaml").write_text(
        yaml.safe_dump(
            {
                "terms": [
                    {"term": "Juan Pérez", "type": "PERSON"},
                    {"term": "ACME Corporation", "type": "ORG"},
                ]
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    config = {
        "detection": {"dictionary": {"files": ["dictionary.yaml"]}},
        "upstreams": {"passthrough_paths": ["openai GET /v1/models"]},
    }
    path = tmp_path / "aliasgate.yaml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    return load_settings(path, env={})


@pytest.fixture
def upstream() -> Iterator[respx.MockRouter]:
    """The mocked OpenAI API. Any request that matches no route fails the test."""
    with respx.mock(base_url=OPENAI, assert_all_called=False) as mock:
        yield mock


@pytest.fixture
def make_client(settings: Settings, upstream: respx.MockRouter) -> ClientFactory:
    """Build a gateway (optionally with other settings or another pseudonymizer) and a client."""

    @asynccontextmanager
    async def factory(
        custom: Settings | None = None, *, pseudonymizer: Pseudonymizer | None = None
    ) -> AsyncIterator[httpx.AsyncClient]:
        async with httpx.AsyncClient() as http_client:
            app = create_app(
                custom or settings, pseudonymizer=pseudonymizer, http_client=http_client
            )
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://gateway.test"
            ) as client:
                yield client

    return factory


@pytest.fixture
async def client(make_client: ClientFactory) -> AsyncIterator[httpx.AsyncClient]:
    """A client of the gateway built with the default test settings."""
    async with make_client() as gateway_client:
        yield gateway_client
