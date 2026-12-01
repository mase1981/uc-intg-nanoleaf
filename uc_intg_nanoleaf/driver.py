"""
Nanoleaf integration driver for Unfolded Circle Remote.

:copyright: (c) 2025 by Meir Miyara.
:license: MPL-2.0, see LICENSE for more details.
"""

from ucapi_framework import BaseIntegrationDriver

from uc_intg_nanoleaf.config import NanoleafConfig
from uc_intg_nanoleaf.device import NanoleafHub
from uc_intg_nanoleaf.remote import NanoleafRemote


class NanoleafDriver(BaseIntegrationDriver[NanoleafHub, NanoleafConfig]):
    """Nanoleaf driver."""

    def __init__(self) -> None:
        super().__init__(
            device_class=NanoleafHub,
            entity_classes=[NanoleafRemote],
            driver_id="uc_intg_nanoleaf",
        )

    def device_from_entity_id(self, entity_id: str) -> str | None:
        return entity_id

    def entity_type_from_entity_id(self, entity_id: str) -> str | None:
        return "remote"
