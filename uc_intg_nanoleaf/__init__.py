"""
Nanoleaf integration for Unfolded Circle Remote Two/3.

:copyright: (c) 2025 by Meir Miyara.
:license: MPL-2.0, see LICENSE for more details.
"""

import asyncio
import json
import logging
import os
import sys
from pathlib import Path


def _find_driver_json() -> str:
    """Locate driver.json in source, Docker and PyInstaller (--add-data) layouts."""
    candidates = [
        Path(getattr(sys, "_MEIPASS", "")) / "driver.json" if getattr(sys, "frozen", False) else None,
        Path(__file__).resolve().parent.parent / "driver.json",
        Path(sys.executable).resolve().parent.parent / "driver.json",
        Path.cwd() / "driver.json",
    ]
    for path in candidates:
        if path is not None and path.is_file():
            return str(path)
    return str(Path(__file__).resolve().parent.parent / "driver.json")


DRIVER_JSON = _find_driver_json()

try:
    with open(DRIVER_JSON, "r", encoding="utf-8") as f:
        __version__ = json.load(f).get("version", "0.0.0")
except (FileNotFoundError, json.JSONDecodeError):
    __version__ = "0.0.0"

__all__ = ["__version__", "main"]

_LOG = logging.getLogger(__name__)


async def main():
    from ucapi import DeviceStates
    from ucapi_framework import get_config_path

    from uc_intg_nanoleaf.config import NanoleafConfig, NanoleafConfigManager, migrate_legacy_config
    from uc_intg_nanoleaf.driver import NanoleafDriver
    from uc_intg_nanoleaf.setup_flow import NanoleafSetupFlow

    level = os.getenv("UC_LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s | %(levelname)-8s | %(name)-22s | %(message)s",
    )
    logging.getLogger("aiohttp").setLevel(logging.WARNING)
    logging.getLogger("websockets.server").setLevel(logging.CRITICAL)
    _LOG.info("Starting Nanoleaf Integration v%s", __version__)

    driver = NanoleafDriver()
    config_path = get_config_path(driver.api.config_dir_path or "")
    migrate_legacy_config(config_path)
    config_manager = NanoleafConfigManager(
        config_path,
        add_handler=driver.on_device_added,
        remove_handler=driver.on_device_removed,
        config_class=NanoleafConfig,
    )
    driver.config_manager = config_manager

    setup_handler = NanoleafSetupFlow.create_handler(driver)
    await driver.api.init(DRIVER_JSON, setup_handler)
    await driver.register_all_device_instances(connect=False)

    count = len(list(config_manager.all()))
    await driver.api.set_device_state(DeviceStates.CONNECTED if count > 0 else DeviceStates.DISCONNECTED)
    _LOG.info("Nanoleaf integration started - %d device(s) configured", count)
    await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
