"""
Nanoleaf device: all paired Nanoleaf units behind one polling device.

:copyright: (c) 2025 by Meir Miyara.
:license: MPL-2.0, see LICENSE for more details.
"""

import asyncio
import logging
import time
from typing import Any, Dict, Optional

from ucapi_framework import DeviceEvents, PollingDevice

from uc_intg_nanoleaf.client import NanoleafClient, NanoleafDevice
from uc_intg_nanoleaf.config import NanoleafConfig

_LOG = logging.getLogger(__name__)

POLL_INTERVAL = 30
REQUEST_TIMEOUT = 8

COLOR_MAP = {
    "RED": (0, 100),
    "GREEN": (120, 100),
    "BLUE": (240, 100),
    "WHITE": (0, 0),
    "PURPLE": (300, 100),
    "YELLOW": (60, 100),
    "WARM": (30, 50),
    "COOL": (210, 30),
}

TEMP_MAP = {
    "WARM": 2700,
    "COOL": 6500,
    "2700K": 2700,
    "4000K": 4000,
    "6500K": 6500,
}


def clean_command_name(name: str) -> str:
    """Clean name for use in commands."""
    cleaned = "".join(c if c.isalnum() else "_" for c in name.upper())
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    return cleaned.strip("_")


class NanoleafHub(PollingDevice):
    """Polls every paired unit and executes remote commands against them."""

    def __init__(self, device_config: NanoleafConfig, **kwargs: Any) -> None:
        super().__init__(device_config, poll_interval=POLL_INTERVAL, **kwargs)
        self._device_config = device_config
        self._client = NanoleafClient()
        self._connect_lock = asyncio.Lock()
        self._state = "UNAVAILABLE"
        self._remote_on = True
        self._units: Dict[str, NanoleafDevice] = {}
        self._online: Dict[str, bool] = {}
        self._power: Dict[str, bool] = {}
        self._global_throttle = 0.0
        self._device_throttle: Dict[str, float] = {}

        for device_id, entry in device_config.devices.items():
            ip_address = entry.get("ip_address")
            auth_token = entry.get("auth_token")
            if ip_address and auth_token:
                self._units[device_id] = NanoleafDevice(ip_address, auth_token, entry)

    @property
    def identifier(self) -> str:
        return self._device_config.identifier

    @property
    def name(self) -> str:
        return self._device_config.name

    @property
    def address(self) -> str:
        return ",".join(unit.ip_address for unit in self._units.values())

    @property
    def log_id(self) -> str:
        return self.name

    @property
    def state(self) -> str:
        return self._state

    @property
    def remote_on(self) -> bool:
        return self._remote_on

    def set_remote_on(self, value: bool) -> None:
        self._remote_on = value
        self.push_update()

    async def connect(self) -> bool:
        async with self._connect_lock:
            return await super().connect()

    async def establish_connection(self) -> None:
        await self._refresh()

    async def poll_device(self) -> None:
        await self._refresh()

    async def disconnect(self) -> None:
        async with self._connect_lock:
            await super().disconnect()
            await self._client.disconnect()
            self._state = "UNAVAILABLE"

    async def _refresh(self) -> None:
        if self._units:
            results = await asyncio.gather(
                *(self._poll_unit(device_id, unit) for device_id, unit in self._units.items())
            )
            any_online = any(results)
        else:
            any_online = False

        if any_online:
            if self._state != "ON":
                _LOG.info("[%s] Nanoleaf reachable", self.log_id)
            self._state = "ON"
        else:
            if self._state != "UNAVAILABLE":
                _LOG.warning("[%s] No Nanoleaf unit reachable", self.log_id)
                self.events.emit(DeviceEvents.DISCONNECTED, self.identifier)
            self._state = "UNAVAILABLE"
        self.push_update()

    async def _poll_unit(self, device_id: str, unit: NanoleafDevice) -> bool:
        info = await self._fetch_info(unit)
        online = info is not None
        if self._online.get(device_id) is not online:
            _LOG.info("[%s] %s is %s", self.log_id, unit.name, "reachable" if online else "unreachable")
        self._online[device_id] = online
        return online

    async def _fetch_info(self, unit: NanoleafDevice) -> Optional[Dict[str, Any]]:
        try:
            info = await asyncio.wait_for(self._client.get_device_info(unit), REQUEST_TIMEOUT)
        except Exception as err:
            _LOG.debug("[%s] %s state query failed: %s", self.log_id, unit.name, err)
            return None
        if not info:
            return None
        state = info.get("state", {})
        unit.is_on = state.get("on", {}).get("value", unit.is_on)
        unit.brightness = state.get("brightness", {}).get("value", unit.brightness)
        unit.hue = state.get("hue", {}).get("value", unit.hue)
        unit.saturation = state.get("sat", {}).get("value", unit.saturation)
        unit.color_temp = state.get("ct", {}).get("value", unit.color_temp)
        for device_id, candidate in self._units.items():
            if candidate is unit:
                self._power[device_id] = bool(unit.is_on)
        return info

    async def _check_throttle(self, device_id: str) -> bool:
        current_time = time.time()
        if current_time - self._global_throttle < 0.1:
            return False
        if current_time - self._device_throttle.get(device_id, 0) < 0.3:
            return False
        self._global_throttle = current_time
        self._device_throttle[device_id] = current_time
        return True

    async def execute_command(self, command: str, throttle: bool = True) -> bool:
        """Execute a named remote command; True when it succeeded or was throttled."""
        try:
            if not self._device_config.devices or command == "NO_DEVICES":
                return False
            if command.startswith("ALL_"):
                return await self._execute_global_command(command)
            return await self._execute_device_command(command, throttle)
        except Exception as e:
            _LOG.error(f"Error executing Nanoleaf command {command}: {e}")
            return False

    async def _execute_global_command(self, command: str) -> bool:
        actions = {
            "ALL_ON": "turn_on",
            "ALL_OFF": "turn_off",
            "ALL_TOGGLE": "toggle",
            "ALL_IDENTIFY": "identify",
        }
        action = actions.get(command)
        if action is None:
            _LOG.warning(f"Unknown global command: {command}")
            return False

        device_ids = list(self._device_config.devices.keys())
        results = await asyncio.gather(
            *(self._execute_device_action_safe(device_id, action) for device_id in device_ids),
            return_exceptions=True,
        )
        success_count = sum(1 for result in results if result is True)
        _LOG.info(f"Global command {command} completed: {success_count}/{len(results)} devices succeeded")
        return success_count > 0

    async def _execute_device_action_safe(self, device_id: str, action: str) -> bool:
        unit = self._units.get(device_id)
        if unit is None:
            _LOG.error(f"Missing IP or auth token for device {device_id}")
            return False
        try:
            if action == "turn_on":
                return await self._execute_device_action(unit, "ON", device_id)
            if action == "turn_off":
                return await self._execute_device_action(unit, "OFF", device_id)
            if action == "toggle":
                return await self._execute_device_action(unit, "TOGGLE", device_id)
            if action == "identify":
                return await self._client.identify_device(unit)
            _LOG.error(f"Unknown action: {action}")
            return False
        except Exception as e:
            _LOG.error(f"Exception executing {action} on device {device_id}: {e}", exc_info=True)
            return False

    async def _get_device_state(self, device_id: str, unit: NanoleafDevice) -> bool:
        info = await self._fetch_info(unit)
        if info is not None:
            return bool(unit.is_on)
        return self._power.get(device_id, False)

    async def _execute_device_command(self, command: str, throttle: bool) -> bool:
        matches = []
        for device_id, device_info in self._device_config.devices.items():
            prefix = clean_command_name(device_info.get("name", f"Device_{device_id}")) + "_"
            if command.startswith(prefix):
                matches.append((len(prefix), device_id, device_info))
        if not matches:
            return False

        _, device_id, device_info = max(matches, key=lambda match: match[0])
        if throttle and not await self._check_throttle(device_id):
            return True

        unit = self._units.get(device_id)
        if unit is None:
            _LOG.error(f"Missing IP or auth token for device {device_info.get('name')}")
            return False
        prefix = clean_command_name(device_info.get("name", f"Device_{device_id}")) + "_"
        return await self._execute_device_action(unit, command[len(prefix):], device_id)

    async def _execute_device_action(self, unit: NanoleafDevice, action: str, device_id: str) -> bool:
        device_info = self._device_config.devices.get(device_id, {})
        try:
            if action == "ON":
                result = await self._client.turn_on(unit)
                if result:
                    self._power[device_id] = True
                return result
            elif action == "OFF":
                result = await self._client.turn_off(unit)
                if result:
                    self._power[device_id] = False
                return result
            elif action == "TOGGLE":
                if await self._get_device_state(device_id, unit):
                    result = await self._client.turn_off(unit)
                    if result:
                        self._power[device_id] = False
                else:
                    result = await self._client.turn_on(unit)
                    if result:
                        self._power[device_id] = True
                return result
            elif action == "IDENTIFY":
                return await self._client.identify_device(unit)
            elif action.startswith("BRIGHTNESS_"):
                if "UP" in action or "DOWN" in action:
                    await self._fetch_info(unit)
                    if "UP" in action:
                        brightness = min(100, unit.brightness + 20)
                    else:
                        brightness = max(1, unit.brightness - 20)
                else:
                    brightness = 50
                    for part in action.split("_"):
                        if part.isdigit():
                            brightness = int(part)
                            break
                return await self._client.set_brightness(unit, brightness)
            elif action.startswith("COLOR_"):
                color_name = action.replace("COLOR_", "")
                if color_name in COLOR_MAP:
                    hue, sat = COLOR_MAP[color_name]
                    await self._client.set_hue(unit, hue)
                    await self._client.set_saturation(unit, sat)
                    return True
                return False
            elif action.startswith("TEMP_"):
                if device_info.get("device_type", "") == "elements":
                    if action == "TEMP_WARM" or "2700K" in action:
                        color_action = "COLOR_WARM"
                    elif action == "TEMP_COOL" or "4000K" in action or "6500K" in action:
                        color_action = "COLOR_COOL"
                    else:
                        _LOG.warning(f"Unknown temperature action for Elements: {action}")
                        return False
                    return await self._execute_device_action(unit, color_action, device_id)

                temp_name = action.replace("TEMP_", "")
                if temp_name in TEMP_MAP:
                    return await self._client.set_color_temperature(unit, TEMP_MAP[temp_name])
                _LOG.warning(f"Unknown temperature setting: {temp_name}")
                return False
            elif action.startswith("EFFECT_"):
                effect_name = action.replace("EFFECT_", "").replace("_", " ")
                effects_list = device_info.get("effects_list", [])
                for effect in effects_list:
                    if clean_command_name(effect) == clean_command_name(effect_name):
                        return await self._client.set_effect(unit, effect)
                if effect_name in effects_list:
                    return await self._client.set_effect(unit, effect_name)
                return False
            else:
                _LOG.warning(f"Unknown action: {action}")
                return False
        except Exception as e:
            _LOG.error(f"Error executing action {action}: {e}", exc_info=True)
            return False
