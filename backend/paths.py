from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.yaml"
STATIC_DIR = ROOT / "static"
TEMPLATE_PATH = ROOT / "templates" / "index.html"
SERVICE_TAG = "ZXF-WebUI/2.0"
