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
    pem.write_text("broken")
    with pytest.raises(SystemExit, match="Invalid GIGACHAT_CA_BUNDLE"):
        check({"GIGACHAT_CA_BUNDLE": str(pem)})


def test_ai_preflight_rejects_private_material(tmp_path):
    from tempfile import NamedTemporaryFile

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    # Reopen by name on Windows, then unlink on exit even if validation fails.
    with NamedTemporaryFile(dir=tmp_path, delete_on_close=False) as bundle:
        bundle.write(
            Ed25519PrivateKey.generate().private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        bundle.close()
        with pytest.raises(SystemExit, match="Use public CA certificates only"):
            launcher["validate_ai"]({"GIGACHAT_CA_BUNDLE": bundle.name})
    assert not Path(bundle.name).exists()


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
