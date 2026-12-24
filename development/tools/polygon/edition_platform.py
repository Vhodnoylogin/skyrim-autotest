"""Resolve an order's declarative edition through the trusted host catalog."""
import json
from pathlib import Path
import subprocess
import sys

from subject_contract import EDITIONS


_CONFIG_VALIDATOR = """
import json
from pathlib import Path
import sys

executor = Path(sys.argv[1])
package = executor / "skyrim_autotest"
sys.path.insert(0, str(executor))
from skyrim_autotest import config, scenarios
for name, module in (("config", config), ("scenarios", scenarios)):
    if Path(module.__file__).resolve() != package / (name + ".py"):
        raise ValueError("Wrong selected executor module")
request = json.load(sys.stdin)
resolved = config.load(request["configuration"])
scenarios.validate(request["scenario"])
print(json.dumps(resolved))
"""


def select(host, edition):
    """Return the catalog entry's canonical, operator-owned selection."""
    if not isinstance(edition, str) or edition not in EDITIONS:
        raise ValueError("Subject edition must be se or vr")
    catalog = host.get("platforms")
    entry = catalog.get(edition) if isinstance(catalog, dict) else None
    if not isinstance(entry, dict) or set(entry) != {"executor", "platformManifest"}:
        raise ValueError(f"No exact operator-configured platform for edition {edition}")
    selection = {"edition": edition}
    for field in ("executor", "platformManifest"):
        value = entry[field]
        if not isinstance(value, str) or not Path(value).is_absolute():
            raise ValueError(f"Platform catalog requires an absolute {field} for edition {edition}")
        selection[field] = str(Path(value).resolve())
    return selection


def load_config(executor, configuration, scenario):
    """Validate with the selected pinned executor in a fresh Python process."""
    request = {"configuration": str(configuration), "scenario": scenario}
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-c", _CONFIG_VALIDATOR, str(executor)],
            input=json.dumps(request), encoding="utf-8", capture_output=True, timeout=30,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("Selected executor configuration validation timed out") from None
    if result.returncode:
        raise ValueError("Selected executor refused the configuration or compiled scenario")
    try:
        config = json.loads(result.stdout)
    except ValueError:
        raise ValueError("Selected executor returned invalid configuration") from None
    if not isinstance(config, dict):
        raise ValueError("Selected executor returned invalid configuration")
    return config
