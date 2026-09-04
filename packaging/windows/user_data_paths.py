"""Resolve the app's real user-data paths for the disposable Windows CI user."""

import json

from viska.core.models.registry import models_dir
from viska.core.settings import default_config_path

if __name__ == "__main__":
    print(json.dumps({"config": str(default_config_path()), "models": str(models_dir())}))
