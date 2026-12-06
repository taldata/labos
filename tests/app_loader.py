import importlib
import os
import sys
from unittest import mock


def import_app(database_url):
    """Import a fresh `app` module bound to `database_url`.

    `config` reads DATABASE_URL at import time, so it is reloaded too.
    """
    env = mock.patch.dict(os.environ, {"DATABASE_URL": database_url, "FLASK_ENV": "development"})
    env.start()
    os.environ.pop("AZURE_FORM_RECOGNIZER_KEY", None)
    with mock.patch("dotenv.load_dotenv"):
        sys.modules.pop("app", None)
        sys.modules.pop("config", None)
        module = importlib.import_module("app")
    return module, env
