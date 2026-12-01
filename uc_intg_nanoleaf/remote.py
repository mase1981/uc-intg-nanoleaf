"""
Nanoleaf remote entity for Unfolded Circle integration.

:copyright: (c) 2025 by Meir Miyara.
:license: MPL-2.0, see LICENSE for more details.
"""

import asyncio
import logging
from typing import Any, Dict, List

from ucapi import StatusCodes
from ucapi.remote import Attributes, Commands, Features, States
from ucapi.ui import Buttons, Size, UiPage, create_btn_mapping, create_ui_text
from ucapi_framework import RemoteEntity

from uc_intg_nanoleaf.config import NanoleafConfig
from uc_intg_nanoleaf.device import NanoleafHub

_LOG = logging.getLogger(__name__)


class NanoleafRemote(RemoteEntity):
    """Nanoleaf remote entity with scalable SKU-based UI organization."""

    def __init__(self, device_config: NanoleafConfig, device: NanoleafHub) -> None:
        self._device = device
        self._discovered_devices = device_config.devices

        simple_commands = self._generate_simple_commands()
        button_mapping = self._generate_button_mapping()
        ui_pages = self._create_scalable_ui_pages()

        super().__init__(
            device_config.identifier,
            device_config.name,
            [Features.ON_OFF, Features.SEND_CMD],
            {Attributes.STATE: States.UNKNOWN},
            simple_commands=simple_commands,
            button_mapping=button_mapping,
            ui_pages=ui_pages,
            cmd_handler=self._handle_command,
        )
        self.subscribe_to_device(device)

        _LOG.info(f"Nanoleaf remote entity created with {len(simple_commands)} commands and {len(ui_pages)} UI pages")

    def _generate_simple_commands(self) -> List[str]:
        """Generate all available commands for discovered devices."""
        commands = []
        
        if not self._discovered_devices:
            return ["NO_DEVICES"]
        
        for device_id, device_info in self._discovered_devices.items():
            device_name = device_info.get("name", f"Device_{device_id}")
            clean_name = self._clean_command_name(device_name)
            
            # Power commands (all devices support)
            commands.extend([f"{clean_name}_ON", f"{clean_name}_OFF", f"{clean_name}_TOGGLE"])
            
            # Brightness commands (all devices support)
            if device_info.get("supports_brightness", True):
                commands.extend([
                    f"{clean_name}_BRIGHTNESS_UP", f"{clean_name}_BRIGHTNESS_DOWN",
                    f"{clean_name}_BRIGHTNESS_25", f"{clean_name}_BRIGHTNESS_50", 
                    f"{clean_name}_BRIGHTNESS_75", f"{clean_name}_BRIGHTNESS_100"
                ])
            
            # Color commands (all devices support)
            if device_info.get("supports_color", True):
                commands.extend([
                    f"{clean_name}_COLOR_RED", f"{clean_name}_COLOR_GREEN", 
                    f"{clean_name}_COLOR_BLUE", f"{clean_name}_COLOR_WHITE",
                    f"{clean_name}_COLOR_WARM", f"{clean_name}_COLOR_COOL",
                    f"{clean_name}_COLOR_PURPLE", f"{clean_name}_COLOR_YELLOW"
                ])
            
            # Color temperature commands
            if device_info.get("supports_color_temp", True):
                commands.extend([
                    f"{clean_name}_TEMP_WARM", f"{clean_name}_TEMP_COOL",
                    f"{clean_name}_TEMP_2700K", f"{clean_name}_TEMP_4000K", f"{clean_name}_TEMP_6500K"
                ])
            
            # Effect commands
            if device_info.get("supports_effects", True):
                effects_list = device_info.get("effects_list", [])
                for effect in effects_list[:10]:  # Limit to 10 effects per device
                    effect_name = self._clean_command_name(effect)
                    commands.append(f"{clean_name}_EFFECT_{effect_name}")
            
            # Identify command
            commands.append(f"{clean_name}_IDENTIFY")
        
        # Global commands for multiple devices
        if len(self._discovered_devices) > 1:
            commands.extend(["ALL_ON", "ALL_OFF", "ALL_TOGGLE", "ALL_IDENTIFY"])
        
        return sorted(list(set(commands)))
    
    def _clean_command_name(self, name: str) -> str:
        """Clean name for use in commands."""
        cleaned = "".join(c if c.isalnum() else "_" for c in name.upper())
        while "__" in cleaned:
            cleaned = cleaned.replace("__", "_")
        return cleaned.strip("_")
    
    def _generate_button_mapping(self) -> List[dict]:
        """Generate physical button mappings."""
        mappings = []
        
        if not self._discovered_devices:
            return mappings
        
        # Map power button to primary device
        primary_device = self._find_primary_device()
        if primary_device:
            device_name = self._clean_command_name(primary_device.get("name", "Device"))
            mappings.append(create_btn_mapping(Buttons.POWER, f"{device_name}_TOGGLE"))
        
        # Map volume buttons to brightness control
        brightness_device = self._find_device_with_capability("supports_brightness")
        if brightness_device:
            device_name = self._clean_command_name(brightness_device.get("name", "Device"))
            mappings.append(create_btn_mapping(Buttons.VOLUME_UP, f"{device_name}_BRIGHTNESS_UP"))
            mappings.append(create_btn_mapping(Buttons.VOLUME_DOWN, f"{device_name}_BRIGHTNESS_DOWN"))
        
        return mappings
    
    def _find_primary_device(self) -> Dict[str, Any]:
        """Find the primary device (first device or largest panel count)."""
        if not self._discovered_devices:
            return {}
        
        # Prioritize by panel count (larger installations first)
        best_device = None
        max_panels = 0
        
        for device_info in self._discovered_devices.values():
            panel_count = device_info.get("panel_count", 0)
            if panel_count > max_panels:
                max_panels = panel_count
                best_device = device_info
        
        return best_device or next(iter(self._discovered_devices.values()))
    
    def _find_device_with_capability(self, capability: str) -> Dict[str, Any]:
        """Find first device with specified capability."""
        for device_info in self._discovered_devices.values():
            if device_info.get(capability, False):
                return device_info
        return {}
    
    def _create_scalable_ui_pages(self) -> List[UiPage]:
        """Create scalable UI pages based on discovered devices."""
        pages = []
        
        if not self._discovered_devices:
            main_page = UiPage(page_id="main", name="No Devices", grid=Size(4, 6))
            main_page.add(create_ui_text("No devices found", 0, 0, Size(4, 1)))
            pages.append(main_page)
            return pages
        
        # Create device directory page
        device_directory = self._create_device_directory_page()
        pages.append(device_directory)
        
        # Create SKU-based control pages
        sku_pages = self._create_sku_control_pages()
        pages.extend(sku_pages)
        
        _LOG.info(f"Created scalable UI: 1 directory + {len(sku_pages)} SKU pages = {len(pages)} total pages")
        return pages
    
    def _create_device_directory_page(self) -> UiPage:
        """Create the main device directory page."""
        directory_page = UiPage(page_id="main", name="Nanoleaf Devices", grid=Size(4, 6))
        directory_page.add(create_ui_text("Nanoleaf Devices", 0, 0, Size(4, 1)))
        
        sku_groups = self._group_devices_by_sku()
        y = 1
        
        for sku, devices in sku_groups.items():
            if y >= 5:
                break
            
            device_type_name = self._get_sku_display_name(sku, devices)
            directory_page.add(create_ui_text(f"{device_type_name}:", 0, y, Size(4, 1)))
            y += 1
            
            for device_id, device_info in devices.items():
                if y >= 5:
                    break
                    
                device_name = device_info.get("name", f"Device {device_id}")
                display_name = device_name[:18] if len(device_name) > 18 else device_name
                panel_count = device_info.get("panel_count", 0)
                
                if panel_count > 0:
                    display_text = f"• {display_name} ({panel_count}p)"
                else:
                    display_text = f"• {display_name}"
                
                directory_page.add(create_ui_text(display_text, 0, y, Size(4, 1)))
                y += 1
        
        # Add global controls if multiple devices
        if len(self._discovered_devices) > 1 and y < 6:
            directory_page.add(create_ui_text("All On", 0, 5, Size(2, 1), "ALL_ON"))
            directory_page.add(create_ui_text("All Off", 2, 5, Size(2, 1), "ALL_OFF"))
        
        return directory_page
    
    def _group_devices_by_sku(self) -> Dict[str, Dict[str, Any]]:
        """Group devices by SKU/model."""
        sku_groups = {}
        
        for device_id, device_info in self._discovered_devices.items():
            sku = device_info.get("sku", "Unknown")
            
            if sku not in sku_groups:
                sku_groups[sku] = {}
            
            sku_groups[sku][device_id] = device_info
        
        return sku_groups
    
    def _get_sku_display_name(self, sku: str, devices: Dict[str, Any]) -> str:
        """Get display name for SKU group."""
        first_device = next(iter(devices.values()))
        device_type = first_device.get("device_type", "")
        
        type_names = {
            "light_panels": "Light Panels",
            "canvas": "Canvas",
            "shapes": "Shapes", 
            "elements": "Elements",
            "lines": "Lines",
            "strip": "LED Strips",
            "panels": "Panels"
        }
        
        friendly_name = type_names.get(device_type, "Devices")
        device_count = len(devices)
        
        if device_count > 1:
            return f"{friendly_name} ({sku}) - {device_count} devices"
        else:
            return f"{friendly_name} ({sku})"
    
    def _create_sku_control_pages(self) -> List[UiPage]:
        """Create control pages for each SKU group."""
        sku_groups = self._group_devices_by_sku()
        pages = []
        
        for sku, devices in sku_groups.items():
            page = self._create_sku_page(sku, devices)
            if page:
                pages.append(page)
        
        return pages
    
    def _create_sku_page(self, sku: str, devices: Dict[str, Any]) -> UiPage:
        """Create a control page for a specific SKU group."""
        page_name = self._get_sku_display_name(sku, devices)
        page_id = f"sku_{sku.replace('-', '_').lower()}"
        page = UiPage(page_id=page_id, name=page_name, grid=Size(4, 6))
        page.add(create_ui_text(page_name, 0, 0, Size(4, 1)))
        
        y = 1
        
        if len(devices) == 1:
            # Single device - full controls
            device_id, device_info = next(iter(devices.items()))
            y = self._add_single_device_controls(page, device_id, device_info, start_y=y)
        else:
            # Multiple devices - compact controls
            y = self._add_multi_device_controls(page, devices, start_y=y)
        
        _LOG.info(f"Created SKU page for {sku}: {len(devices)} devices, {y} rows used")
        return page
    
    def _add_single_device_controls(self, page: UiPage, device_id: str, device_info: Dict[str, Any], start_y: int) -> int:
        """Add comprehensive controls for a single device."""
        device_name = device_info.get("name", f"Device {device_id}")
        clean_name = self._clean_command_name(device_name)
        y = start_y
        
        # Power controls
        page.add(create_ui_text("On", 0, y, Size(1, 1), f"{clean_name}_ON"))
        page.add(create_ui_text("Off", 1, y, Size(1, 1), f"{clean_name}_OFF"))
        page.add(create_ui_text("Toggle", 2, y, Size(2, 1), f"{clean_name}_TOGGLE"))
        y += 1
        
        # Brightness presets
        if y < 6:
            page.add(create_ui_text("25%", 0, y, Size(1, 1), f"{clean_name}_BRIGHTNESS_25"))
            page.add(create_ui_text("50%", 1, y, Size(1, 1), f"{clean_name}_BRIGHTNESS_50"))
            page.add(create_ui_text("75%", 2, y, Size(1, 1), f"{clean_name}_BRIGHTNESS_75"))
            page.add(create_ui_text("100%", 3, y, Size(1, 1), f"{clean_name}_BRIGHTNESS_100"))
            y += 1
        
        # Color presets
        if y < 6:
            page.add(create_ui_text("Red", 0, y, Size(1, 1), f"{clean_name}_COLOR_RED"))
            page.add(create_ui_text("Green", 1, y, Size(1, 1), f"{clean_name}_COLOR_GREEN"))
            page.add(create_ui_text("Blue", 2, y, Size(1, 1), f"{clean_name}_COLOR_BLUE"))
            page.add(create_ui_text("White", 3, y, Size(1, 1), f"{clean_name}_COLOR_WHITE"))
            y += 1
        
        # Color temperature
        if y < 6:
            page.add(create_ui_text("Warm", 0, y, Size(2, 1), f"{clean_name}_TEMP_WARM"))
            page.add(create_ui_text("Cool", 2, y, Size(2, 1), f"{clean_name}_TEMP_COOL"))
            y += 1
        
        # Effects (first 4)
        effects_list = device_info.get("effects_list", [])
        if effects_list and y < 6:
            for i, effect in enumerate(effects_list[:4]):
                if y >= 6:
                    break
                effect_name = self._clean_command_name(effect)
                display_name = effect[:8] if len(effect) > 8 else effect
                page.add(create_ui_text(display_name, i, y, Size(1, 1), f"{clean_name}_EFFECT_{effect_name}"))
                
                if (i + 1) % 4 == 0:
                    y += 1
            
            if len(effects_list) % 4 != 0:
                y += 1
        
        # Identify button
        if y < 6:
            page.add(create_ui_text("Identify", 0, y, Size(2, 1), f"{clean_name}_IDENTIFY"))
        
        return y + 1
    
    def _add_multi_device_controls(self, page: UiPage, devices: Dict[str, Any], start_y: int) -> int:
        """Add compact controls for multiple devices."""
        y = start_y
        
        # List devices with toggle controls
        for device_id, device_info in devices.items():
            if y >= 5:
                break
                
            device_name = device_info.get("name", f"Device {device_id}")
            clean_name = self._clean_command_name(device_name)
            
            display_name = device_name[:12] if len(device_name) > 12 else device_name
            panel_count = device_info.get("panel_count", 0)
            
            if panel_count > 0:
                display_text = f"{display_name} ({panel_count}p)"
            else:
                display_text = display_name
            
            page.add(create_ui_text(display_text, 0, y, Size(2, 1)))
            page.add(create_ui_text("Toggle", 2, y, Size(2, 1), f"{clean_name}_TOGGLE"))
            y += 1
        
        # Global controls at bottom
        if y < 6:
            page.add(create_ui_text("All On", 0, 5, Size(2, 1), "ALL_ON"))
            page.add(create_ui_text("All Off", 2, 5, Size(2, 1), "ALL_OFF"))
        
        return y

    async def sync_state(self) -> None:
        if self._device.state == "UNAVAILABLE":
            self.update({Attributes.STATE: States.UNAVAILABLE})
            return
        self.update({Attributes.STATE: States.ON if self._device.remote_on else States.OFF})

    async def _handle_command(self, entity: Any, cmd_id: str, params: dict[str, Any] | None) -> StatusCodes:
        params = params or {}
        try:
            if cmd_id == Commands.ON:
                self._device.set_remote_on(True)
                return StatusCodes.OK
            if cmd_id == Commands.OFF:
                self._device.set_remote_on(False)
                return StatusCodes.OK

            if cmd_id == Commands.SEND_CMD:
                if "command" not in params:
                    return StatusCodes.BAD_REQUEST
                repeat = max(1, int(params.get("repeat", 1) or 1))
                commands = [str(params["command"])] * repeat
            elif cmd_id == Commands.SEND_CMD_SEQUENCE:
                sequence = params.get("sequence", [])
                commands = sequence.split(",") if isinstance(sequence, str) else list(sequence or [])
                if not commands:
                    return StatusCodes.BAD_REQUEST
            else:
                return StatusCodes.NOT_IMPLEMENTED

            delay = int(params.get("delay", 0) or 0) / 1000
            throttle = len(commands) == 1
            for index, command in enumerate(commands):
                if not await self._device.execute_command(str(command).strip(), throttle=throttle):
                    return StatusCodes.SERVER_ERROR
                if delay and index < len(commands) - 1:
                    await asyncio.sleep(delay)
            return StatusCodes.OK
        except Exception as e:
            _LOG.error("Error handling remote command %s: %s", cmd_id, e, exc_info=True)
            return StatusCodes.SERVER_ERROR
