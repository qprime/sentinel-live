from importlib import import_module


def test_installed_package_imports() -> None:
    assert import_module("sentinel_live").__name__ == "sentinel_live"
