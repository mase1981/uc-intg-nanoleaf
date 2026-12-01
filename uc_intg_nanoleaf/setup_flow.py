"""
Setup flow for Nanoleaf integration: discovery, device selection and simultaneous pairing.

:copyright: (c) 2025 by Meir Miyara.
:license: MPL-2.0, see LICENSE for more details.
"""

import asyncio
import ipaddress
import logging
import socket
from typing import Any, Dict, List, Tuple

from ucapi import RequestUserInput
from ucapi_framework import BaseSetupFlow

from uc_intg_nanoleaf.client import NanoleafClient, NanoleafDevice
from uc_intg_nanoleaf.config import (
    DEFAULT_API_PORT,
    DEFAULT_DEVICE_ID,
    DEFAULT_DEVICE_NAME,
    NanoleafConfig,
    build_device_entry,
)

_LOG = logging.getLogger(__name__)

MAX_SELECTABLE_DEVICES = 3
PAIRING_TIMEOUT = 30.0


def _local_base_ip() -> str:
    """First three octets of this host's LAN address (fallback 192.168.1)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("10.255.255.255", 1))
            return ".".join(sock.getsockname()[0].split(".")[:3])
    except OSError:
        return "192.168.1"


def _label(setting_id: str, label: str, value: str) -> dict:
    return {"id": setting_id, "label": {"en": label}, "field": {"label": {"value": {"en": value}}}}


class NanoleafSetupFlow(BaseSetupFlow[NanoleafConfig]):
    """Nanoleaf setup: find units, pick up to three, pair them together."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._phase = "start"
        self._found: List[Tuple[str, int]] = []
        self._selected: List[Tuple[str, int]] = []

    def get_manual_entry_form(self, error: str = "") -> RequestUserInput:
        self._phase = "start"
        self._found = []
        self._selected = []
        settings: List[dict] = []
        if error:
            settings.append(_label("error", "", f"⚠️ {error}"))
        settings.extend([
            {
                "id": "discovery_method",
                "label": {"en": "Discovery Method"},
                "field": {
                    "dropdown": {
                        "value": "auto",
                        "items": [
                            {"id": "auto", "label": {"en": "Auto Discovery (mDNS)"}},
                            {"id": "manual", "label": {"en": "Manual IP Entry"}},
                            {"id": "scan", "label": {"en": "Network Scan (slower)"}},
                        ],
                    }
                },
            },
            {
                "id": "manual_ip",
                "label": {"en": "Device IP Address (if manual)"},
                "field": {"text": {"value": ""}},
            },
        ])
        return RequestUserInput({"en": "Nanoleaf Device Discovery"}, settings)

    async def query_device(self, input_values: dict[str, Any]) -> NanoleafConfig | RequestUserInput:
        if self._phase == "select":
            return await self._handle_selection(input_values)
        if self._phase == "pair":
            return await self._handle_pairing()
        return await self._handle_discovery_choice(input_values)

    async def _handle_discovery_choice(self, input_values: dict[str, Any]) -> RequestUserInput:
        method = str(input_values.get("discovery_method", "auto"))
        client = NanoleafClient()
        try:
            if method == "manual":
                manual_ip = str(input_values.get("manual_ip", "") or "").strip()
                try:
                    ipaddress.ip_address(manual_ip)
                except ValueError:
                    return self.get_manual_entry_form("Enter a valid IP address.")
                found = [(manual_ip, DEFAULT_API_PORT)]
            elif method == "scan":
                found = await client.discovery.scan_ip_range(_local_base_ip())
            else:
                found = await client.discover_devices(use_mdns=True, scan_network=False)
        except Exception as err:
            _LOG.error("Discovery failed: %s", err)
            return self.get_manual_entry_form("Discovery failed.")
        finally:
            await client.disconnect()

        found = list(dict.fromkeys(found))
        if not found:
            return self.get_manual_entry_form("No Nanoleaf devices found. Try manual IP entry or a network scan.")

        self._found = found
        self._phase = "select"
        return self._selection_form()

    def _selection_form(self, error: str = "") -> RequestUserInput:
        shown = self._found[:MAX_SELECTABLE_DEVICES]
        settings: List[dict] = []
        if error:
            settings.append(_label("error", "", f"⚠️ {error}"))
        settings.append(_label(
            "info_text",
            "Device Selection",
            f"Found {len(self._found)} Nanoleaf devices. Select up to {len(shown)} for quick setup:",
        ))
        for index, (ip_address, port) in enumerate(shown):
            settings.append({
                "id": f"device_{index}",
                "label": {"en": f"Nanoleaf at {ip_address}:{port}"},
                "field": {"checkbox": {"value": index == 0}},
            })
        if len(self._found) > len(shown):
            settings.append(_label(
                "additional_note",
                "Additional Devices",
                f"{len(self._found) - len(shown)} more devices found - can be added after initial setup",
            ))
        return RequestUserInput({"en": "Select Nanoleaf Devices"}, settings)

    async def _handle_selection(self, input_values: dict[str, Any]) -> RequestUserInput:
        selected = []
        for index, device in enumerate(self._found[:MAX_SELECTABLE_DEVICES]):
            if str(input_values.get(f"device_{index}", "false")).lower() == "true":
                selected.append(device)
        if not selected:
            return self._selection_form("Select at least one device.")

        self._selected = selected
        self._phase = "pair"
        return self._pairing_form()

    def _pairing_form(self, error: str = "") -> RequestUserInput:
        count = len(self._selected)
        device_list = "\n".join(f"• {ip}:{port}" for ip, port in self._selected)
        settings: List[dict] = []
        if error:
            settings.append(_label("error", "", f"⚠️ {error}"))
        settings.append(_label(
            "pairing_info",
            f"Ready to pair {count} selected devices:",
            f"STEP 1: Press and hold the power button on ALL {count} selected devices for 5-7 seconds "
            f"until LEDs flash\n\nSTEP 2: Click Next immediately after pressing all buttons\n\n"
            f"Devices to pair:\n{device_list}",
        ))
        return RequestUserInput({"en": f"Pair {count} Nanoleaf Devices"}, settings)

    async def _handle_pairing(self) -> NanoleafConfig | RequestUserInput:
        client = NanoleafClient()
        try:
            results = await asyncio.wait_for(
                asyncio.gather(
                    *(self._pair_device(client, ip, port) for ip, port in self._selected),
                    return_exceptions=True,
                ),
                timeout=PAIRING_TIMEOUT,
            )
        except asyncio.TimeoutError:
            return self._pairing_form("Pairing timed out - devices may not have been in pairing mode.")
        finally:
            await client.disconnect()

        existing = self.config.get(DEFAULT_DEVICE_ID)
        devices: Dict[str, Dict[str, Any]] = dict(existing.devices) if existing else {}
        paired = 0
        for (ip_address, port), result in zip(self._selected, results):
            if isinstance(result, Exception) or result is None:
                _LOG.error("Pairing failed for %s: %s", ip_address, result)
                continue
            auth_token, device_info = result
            device_id, entry = build_device_entry(ip_address, auth_token, device_info, port)
            devices[device_id] = entry
            paired += 1

        if paired == 0:
            return self._pairing_form("No device could be paired. Press the power button for 5-7 seconds and retry.")

        if existing:
            self._add_mode = False
            self._selected_config_id = existing.identifier
        self._phase = "start"
        return NanoleafConfig(
            identifier=DEFAULT_DEVICE_ID,
            name=existing.name if existing else DEFAULT_DEVICE_NAME,
            devices=devices,
        )

    async def _pair_device(self, client: NanoleafClient, ip_address: str, port: int):
        auth_token = await client.pair_device(ip_address, port)
        if not auth_token:
            return None
        device_info = await client.get_device_info(NanoleafDevice(ip_address, auth_token))
        if not device_info:
            device_info = {"name": f"Nanoleaf {ip_address}", "model": "Unknown"}
        return auth_token, device_info
