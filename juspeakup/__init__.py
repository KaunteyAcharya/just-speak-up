__version__ = "0.3.2"

import os as _os

# No usage reporting from the model-download library: model files are fetched, nothing about you is sent.
_os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
