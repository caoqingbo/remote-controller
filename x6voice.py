# -*- coding: utf-8 -*-
"""X6/T1 ATVV voice bridge: toggle by voice key, output PCM to VB-CABLE."""
import argparse
import asyncio
import struct
from types import SimpleNamespace

import numpy as np
from bleak import BleakClient
from bleak.backends.device import BLEDevice

sd = None  # Loaded only after BLE connects; early PortAudio loading can block WinRT.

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
        return np.asarray(out, dtype=np.int16)


def find_output(name="CABLE Input"):
    candidates = []
    for index, device in enumerate(sd.query_devices()):
        if name.lower() in device["name"].lower() and device["max_output_channels"] > 0:
            hostapi = sd.query_hostapis(device["hostapi"])["name"]
            candidates.append((0 if hostapi == "Windows DirectSound" else 1, index))
    if candidates:
        return sorted(candidates)[0][1]
    raise RuntimeError("VB-CABLE output endpoint not found: " + name)


class VoiceBridge:
    def __init__(self, address, output_name="CABLE Input"):
        self.address = address
        self.output_name = output_name
        self.decoder = ImaAdpcm()
        self.session_id = 0
        self.streaming = False
        self.client = None
        self.stream = None
        self.loop = None
        self.audio_q = asyncio.Queue(maxsize=100)
        self.packets = 0
        self.samples = 0

    def _on_audio(self, _, value):
        samples = self.decoder.decode(bytes(value))
        self.packets += 1
        self.samples += len(samples)
        self.loop.call_soon_threadsafe(self._enqueue_audio, samples)

    def _enqueue_audio(self, samples):
        if not self.audio_q.full():
            self.audio_q.put_nowait(samples)

    async def _pump_audio(self):
        while True:
            samples = await self.audio_q.get()
            stereo = np.column_stack((samples, samples)).reshape(-1, 2)
            await asyncio.to_thread(self.stream.write, stereo)

    def _on_control(self, _, value):
        data = bytes(value)
        print("Control:", data.hex(" "), flush=True)
        if data and data[0] == 0x08:
            self.loop.call_soon_threadsafe(self._toggle)
        elif data and data[0] == 0x04:
            self.session_id = data[3] if len(data) > 3 else 0
            self.streaming = True
            print("麦克风已开启，再次按语音键可关闭", flush=True)
        elif data and data[0] == 0x0A and len(data) >= 7:
            self.decoder.sync(struct.unpack(">h", data[4:6])[0], data[6])
        elif data and data[0] == 0x00:
            self.streaming = False
            print("麦克风已关闭", flush=True)

    def _toggle(self):
        asyncio.create_task(self.close_mic() if self.streaming else self.open_mic())

    async def open_mic(self):
        if not self.streaming and self.client and self.client.is_connected:
            await self.client.write_gatt_char(TX, MIC_OPEN, response=False)

    async def close_mic(self):
        if self.client and self.client.is_connected:
            await self.client.write_gatt_char(TX, bytes([0x0D, self.session_id]), response=False)

    async def run(self, seconds=60, auto_open=False):
        global sd
        self.loop = asyncio.get_running_loop()
        address_int = int(self.address.replace(":", ""), 16)
        details = SimpleNamespace(adv=SimpleNamespace(bluetooth_address=address_int), scan=None)
        device = BLEDevice(self.address, "X6-Remote", details)
        pump = None
        try:
            async with BleakClient(device, timeout=20) as client:
                self.client = client
                if not client.services.get_service(SERVICE):
                    raise RuntimeError("ATVV service not found")
                await client.start_notify(CONTROL, self._on_control)
                await client.start_notify(AUDIO, self._on_audio)
                await client.write_gatt_char(TX, GET_CAPABILITIES, response=False)
                print("蓝牙已连接", flush=True)
                import sounddevice as sd
                output = find_output(self.output_name)
                def start_audio():
                    self.stream = sd.OutputStream(device=output, samplerate=16000, channels=2,
                                                  dtype="int16", blocksize=256)
                    self.stream.start()
                await asyncio.to_thread(start_audio)
                pump = asyncio.create_task(self._pump_audio())
                print("音频输出:", sd.query_devices(output)["name"], flush=True)
                print("按一下语音键开始，再按一下结束。", flush=True)
                if auto_open:
                    await self.open_mic()
                await asyncio.sleep(seconds)
                if self.streaming:
                    await self.close_mic()
                    await asyncio.sleep(1)
                await client.stop_notify(AUDIO)
                await client.stop_notify(CONTROL)
        finally:
            if pump:
                pump.cancel()
            if self.stream:
                await asyncio.to_thread(self.stream.stop)
                await asyncio.to_thread(self.stream.close)
        print("统计: packets=%d samples=%d audioSeconds=%.3f" %
              (self.packets, self.samples, self.samples / 16000), flush=True)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--address", default="A4:7E:B3:28:E7:C4")
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--output", default="CABLE Input")
    parser.add_argument("--open", action="store_true", help="open immediately instead of waiting for voice key")
    args = parser.parse_args()
    await VoiceBridge(args.address, args.output).run(args.seconds, args.open)


if __name__ == "__main__":
    asyncio.run(main())
