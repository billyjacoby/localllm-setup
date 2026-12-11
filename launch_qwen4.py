"""Start Basalt's server from its own release folder, with the API key kept off the command line."""
import os
import runpy
import sys
from pathlib import Path

# The gateway passes the runtime folder and the key in the environment.
runtime = Path(os.environ.pop("BASALT_RUNTIME"))
os.chdir(runtime)
sys.argv.extend(["--api-key", os.environ.pop("BASALT_GATEWAY_KEY")])
runpy.run_path(str(runtime / "serve/server.py"), run_name="__main__")
