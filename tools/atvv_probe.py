# -*- coding: utf-8 -*-
"""T6 ATVV capability probe. Never opens the microphone or records audio."""
import argparse
import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice

SERVICE = "ab5e0001-5a21-4f05-bc7d-af01f617b664"
TX = "ab5e0002-5a21-4f05-bc7d-af01f617b664"
AUDIO = "ab5e0003-5a21-4f05-bc7d-af01f617b664"
CONTROL = "ab5e0004-5a21-4f05-bc7d-af01f617b664"
GET_CAPABILITIES = bytes([0x0A, 0x01, 0x00, 0x00, 0x03, 0x03])


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--address", default="13:D5:EF:6F:CD:43")
    parser.add_argument("--capabilities", action="store_true",
                        help="subscribe to Control and send GET_CAPABILITIES; never sends MIC_OPEN")
    args = parser.parse_args()

    print("Scanning for", args.address, flush=True)
    device = await BleakScanner.find_device_by_address(args.address, timeout=8)
    if not device:
        # Avoid Bleak's second mandatory scan by supplying the paired address directly.
        print("No advertisement; trying the paired address directly", flush=True)
        address_int = int(args.address.replace(":", ""), 16)
        details = SimpleNamespace(adv=SimpleNamespace(bluetooth_address=address_int), scan=None)
        device = BLEDevice(args.address, "T6-Remote", details, rssi=0)
    print("Target:", device.name, device.address, flush=True)

    notifications = []

    def on_control(_, data):
        value = bytes(data)
        notifications.append(value.hex(" "))
        print("Control:", value.hex(" "), flush=True)

    async with BleakClient(device, timeout=20) as client:
        print("Connected:", client.is_connected, flush=True)
        service = client.services.get_service(SERVICE)
        result = {
            "ok": True,
            "name": "T6-Remote" if isinstance(device, str) else device.name,
            "address": device if isinstance(device, str) else device.address,
            "atvvServicePresent": service is not None,
            "characteristics": [],
            "capabilitiesRequested": False,
            "notifications": notifications,
            "microphoneOpened": False,
            "checkedAt": datetime.now().isoformat(timespec="seconds"),
        }
        if not service:
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 3
        for char in service.characteristics:
            result["characteristics"].append({
                "uuid": char.uuid,
                "properties": list(char.properties),
            })
            print("Characteristic:", char.uuid, char.properties, flush=True)
        if args.capabilities:
            await client.start_notify(CONTROL, on_control)
            await client.write_gatt_char(TX, GET_CAPABILITIES, response=False)
            result["capabilitiesRequested"] = True
            print("GET_CAPABILITIES sent; waiting 5 seconds (MIC_OPEN will not be sent)", flush=True)
            await asyncio.sleep(5)
            await client.stop_notify(CONTROL)
        print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
        return 0 if not args.capabilities or notifications else 4


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
