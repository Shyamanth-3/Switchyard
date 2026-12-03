import importlib
import pkgutil

import pytest

import evals
import interfaces
import procurement_core
from procurement_core.config import Settings

MODULES = [
    m.name
    for package in (procurement_core, interfaces, evals)
    for m in pkgutil.walk_packages(package.__path__, package.__name__ + ".")
]


@pytest.mark.parametrize("name", MODULES)
def test_every_module_imports(name):
    importlib.import_module(name)


def test_settings(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "any/model")
    monkeypatch.setenv("LLM_API_KEY", "secret-key")
    settings = Settings(_env_file=None)
    assert settings.llm_model == "any/model"
    assert "secret-key" not in repr(settings)


def test_no_default_model(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "")
    assert Settings(_env_file=None).llm_model is None
