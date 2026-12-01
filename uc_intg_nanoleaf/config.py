"""
Configuration for Nanoleaf integration.

:copyright: (c) 2025 by Meir Miyara.
:license: MPL-2.0, see LICENSE for more details.
"""

import json
import logging
import os
import tempfile
from dataclasses import dataclass, field
from typing import Any, Dict, Tuple

from ucapi_framework import BaseConfigManager

_LOG = logging.getLogger(__name__)

DEFAULT_DEVICE_ID = "nanoleaf_remote_main"
DEFAULT_DEVICE_NAME = "Nanoleaf Remote"
DEFAULT_API_PORT = 16021


@dataclass
class NanoleafConfig:
    """All paired Nanoleaf units, controlled through one remote entity."""

    identifier: str = DEFAULT_DEVICE_ID
    name: str = DEFAULT_DEVICE_NAME
    devices: Dict[str, Dict[str, Any]] = field(default_factory=dict)


class NanoleafConfigManager(BaseConfigManager[NanoleafConfig]):
    """Configuration manager for the Nanoleaf installation."""


def determine_device_type(device_info: Dict[str, Any]) -> str:
    """Determine device type based on device information."""
    model = device_info.get("model", "").upper()
    name = device_info.get("name", "").upper()

    if "NL22" in model or "NL42" in model:
        return "light_panels"
    elif "NL29" in model:
        return "canvas"
    elif "NL52" in model or "NL59" in model:
        return "shapes"
    elif "NL64" in model:
        return "elements"
    elif "NL69" in model:
        return "lines"

    if "ELEMENTS" in name:
        return "elements"
    elif "CANVAS" in name:
        return "canvas"
    elif "SHAPES" in name:
        return "shapes"
    elif "LINES" in name:
        return "lines"
    elif "STRIP" in name:
        return "strip"

    return "panels"


def determine_sku(device_info: Dict[str, Any]) -> str:
    """Determine SKU/model identifier."""
    model = device_info.get("model", "Unknown")
    if model and model != "Unknown":
        return model
    return determine_device_type(device_info).upper()


def build_device_entry(
    ip_address: str, auth_token: str, device_info: Dict[str, Any], port: int = DEFAULT_API_PORT
) -> Tuple[str, Dict[str, Any]]:
    """Build the stored entry for a paired Nanoleaf unit."""
    device_id = f"{ip_address.replace('.', '_')}_{port}"
    effects_list = device_info.get("effects", {}).get("effectsList", [])
    entry = {
        "ip_address": ip_address,
        "port": port,
        "auth_token": auth_token,
        "name": device_info.get("name", f"Nanoleaf {device_id}"),
        "model": device_info.get("model", "Unknown"),
        "serial_no": device_info.get("serialNo", ""),
        "firmware_version": device_info.get("firmwareVersion", ""),
        "manufacturer": device_info.get("manufacturer", "Nanoleaf"),
        "effects": device_info.get("effects", {}),
        "supports_color": True,
        "supports_brightness": True,
        "supports_effects": len(effects_list) > 0,
        "supports_color_temp": True,
        "supports_layout": "panelLayout" in device_info,
        "effects_list": effects_list,
        "current_effect": device_info.get("effects", {}).get("select", ""),
        "panel_count": device_info.get("panelLayout", {}).get("layout", {}).get("numPanels", 0),
        "device_type": determine_device_type(device_info),
        "sku": determine_sku(device_info),
    }
    return device_id, entry


def migrate_legacy_config(config_dir: str) -> bool:
    """Convert the pre-framework config.json ({"devices": {...}}) into the framework device list."""
    config_file = os.path.join(config_dir, "config.json")
    if not os.path.exists(config_file):
        return False
    try:
        with open(config_file, "r", encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, ValueError) as err:
        _LOG.error("Cannot read %s for migration: %s", config_file, err)
        return False
    if not isinstance(data, dict):
        return False

    devices = data.get("devices")
    devices = devices if isinstance(devices, dict) else {}
    configured = any(isinstance(entry, dict) and entry.get("auth_token") for entry in devices.values())
    converted = (
        [{"identifier": DEFAULT_DEVICE_ID, "name": DEFAULT_DEVICE_NAME, "devices": devices}] if configured else []
    )

    backup_file = config_file + ".legacy"
    try:
        if not os.path.exists(backup_file):
            with open(backup_file, "w", encoding="utf-8") as file:
                json.dump(data, file, indent=2, ensure_ascii=False)
        fd, tmp_path = tempfile.mkstemp(dir=config_dir, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(converted, file, ensure_ascii=False)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp_path, config_file)
    except OSError as err:
        _LOG.error("Cannot migrate %s: %s", config_file, err)
        return False
    _LOG.info("Migrated legacy configuration (%d unit(s))", len(devices) if configured else 0)
    return True
