# -*- coding: utf-8 -*-
"""Five-second ATVV microphone test with safe close and WAV output."""
import argparse
import asyncio
import json
import struct
import wave
from pathlib import Path
from types import SimpleNamespace

from bleak import BleakClient
from bleak.backends.device import BLEDevice

SERVICE = "ab5e0001-5a21-4f05-bc7d-af01f617b664"
TX = "ab5e0002-5a21-4f05-bc7d-af01f617b664"
AUDIO = "ab5e0003-5a21-4f05-bc7d-af01f617b664"
CONTROL = "ab5e0004-5a21-4f05-bc7d-af01f617b664"
GET_CAPABILITIES = bytes([0x0A, 0x01, 0x00, 0x00, 0x03, 0x03])
MIC_OPEN = bytes([0x0C, 0x00])
STEP_TABLE = [
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31,
    34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130,
    143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408,
    449, 494, 544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282,
    1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327,
    3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630,
    9493, 10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350,
    22385, 24623, 27086, 29794, 32767,
]
INDEX_TABLE = [-1, -1, -1, -1, 2, 4, 6, 8]


class ImaAdpcm:
    def __init__(self):
        self.predictor = 0
        self.step_index = 0

    def sync(self, predictor, step_index):
        self.predictor = predictor
        self.step_index = max(0, min(88, step_index))

    def decode(self, data):
        out = []
        for byte in data:
            for nibble in (byte >> 4, byte & 0x0F):
                step = STEP_TABLE[self.step_index]
                diff = step >> 3
                if nibble & 4:
                    diff += step
                if nibble & 2:
                    diff += step >> 1
                if nibble & 1:
                    diff += step >> 2
                self.predictor += -diff if nibble & 8 else diff
                self.predictor = max(-32768, min(32767, self.predictor))
                self.step_index = max(0, min(88, self.step_index + INDEX_TABLE[nibble & 7]))
                out.append(self.predictor)
        return struct.pack("<%dh" % len(out), *out)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--address", default="A4:7E:B3:28:E7:C4")
    parser.add_argument("--seconds", type=int, default=5)
    parser.add_argument("--output", default="tools/atvv_test.wav")
    args = parser.parse_args()
    address_int = int(args.address.replace(":", ""), 16)
    details = SimpleNamespace(adv=SimpleNamespace(bluetooth_address=address_int), scan=None)
    device = BLEDevice(args.address, "T6-Remote", details)
    decoder = ImaAdpcm()
    capabilities = asyncio.Event()
    audio_started = asyncio.Event()
    stopped = asyncio.Event()
    session_id = 0
    packets = 0
    compressed_bytes = 0
    pcm = bytearray()
    controls = []

    def on_control(_, value):
        nonlocal session_id
        data = bytes(value)
        controls.append(data.hex(" "))
        print("Control:", data.hex(" "), flush=True)
        if data and data[0] == 0x0B:
            capabilities.set()
        elif data and data[0] == 0x04:
            session_id = data[3] if len(data) > 3 else 0
            audio_started.set()
        elif data and data[0] == 0x0A and len(data) >= 7:
            predictor = struct.unpack(">h", data[4:6])[0]
            decoder.sync(predictor, data[6])
        elif data and data[0] == 0x00:
            stopped.set()

    def on_audio(_, value):
        nonlocal packets, compressed_bytes
        data = bytes(value)
        packets += 1
        compressed_bytes += len(data)
        pcm.extend(decoder.decode(data))

    async with BleakClient(device, timeout=20) as client:
        if not client.services.get_service(SERVICE):
            raise RuntimeError("ATVV service not found")
        await client.start_notify(CONTROL, on_control)
        await client.start_notify(AUDIO, on_audio)
        await client.write_gatt_char(TX, GET_CAPABILITIES, response=False)
        await asyncio.wait_for(capabilities.wait(), timeout=5)
        print("Opening microphone for", args.seconds, "seconds", flush=True)
        await client.write_gatt_char(TX, MIC_OPEN, response=False)
        try:
            await asyncio.wait_for(audio_started.wait(), timeout=5)
        except asyncio.TimeoutError:
            print("No AUDIO_START; waiting for audio packets anyway", flush=True)
        await asyncio.sleep(args.seconds)
        print("Closing microphone; session", session_id, flush=True)
        await client.write_gatt_char(TX, bytes([0x0D, session_id]), response=False)
        try:
            await asyncio.wait_for(stopped.wait(), timeout=2)
        except asyncio.TimeoutError:
            pass
        await client.stop_notify(AUDIO)
        await client.stop_notify(CONTROL)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(pcm)
    result = {
        "ok": packets > 0,
        "audioPackets": packets,
        "compressedBytes": compressed_bytes,
        "pcmBytes": len(pcm),
        "durationSeconds": len(pcm) / 2 / 16000,
        "controls": controls,
        "closed": stopped.is_set(),
        "output": str(output.resolve()),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if packets > 0 else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
