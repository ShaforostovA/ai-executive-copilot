import runpy
from pathlib import Path

import pytest

launcher = runpy.run_path(str(Path(__file__).parents[2] / "infra/scripts/local_live.py"))
validate = launcher["validate_providers"]


def test_ai_preflight_validates_public_ca_and_scope(tmp_path):
    import certifi

    check = launcher["validate_ai"]
    check({})
    check({"GIGACHAT_SCOPE": "GIGACHAT_API_B2B", "GIGACHAT_CA_BUNDLE": certifi.where()})
    with pytest.raises(SystemExit, match="SCOPE"):
        check({"GIGACHAT_SCOPE": "wrong"})
    pem = tmp_path / "ca.pem"
    for data in ("broken", "-----BEGIN PRIVATE KEY-----"):
        pem.write_text(data)
        with pytest.raises(SystemExit):
            check({"GIGACHAT_CA_BUNDLE": str(pem)})


@pytest.mark.parametrize("name", ["api", "telegram", "transcription-worker", "migrate"])
@pytest.mark.parametrize(
    ("key", "unsafe"),
    [
        ("COPILOT_ENVIRONMENT", "development"),
        ("COPILOT_USE_DEMO_REPOSITORY", "true"),
        ("COPILOT_SEMANTIC_USE_MOCK_PROVIDERS", "1"),
        ("COPILOT_ASSISTANT_USE_MOCK_PROVIDER", "True"),
        ("COPILOT_TRANSCRIPTION_MINUTES_EXTRACTOR", "mock"),
        ("COPILOT_TRANSCRIPTION_PROVIDER", "mock"),
    ],
)
def test_live_rejects_demo_in_each_service(name, key, unsafe):
    settings = {"COPILOT_ENVIRONMENT": "production"}
    services = {name: {"environment": settings}}
    validate(services)
    settings[key] = unsafe
    with pytest.raises(SystemExit, match="Unsafe provider"):
        validate(services)
