import runpy
from pathlib import Path

import pytest

validate = runpy.run_path(str(Path(__file__).parents[2] / "infra/scripts/local_live.py"))[
    "validate_providers"
]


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
