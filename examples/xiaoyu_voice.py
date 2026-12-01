"""Send a short mono 16 kHz PCM WAV into a real-time call and save the 24 kHz reply."""

import argparse
import asyncio
import json
import os
import time
import uuid
import wave
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from websockets.asyncio.client import connect

INPUT_RATE = 16_000
OUTPUT_RATE = 24_000
FRAME_SECONDS = 0.1
FRAME_BYTES = int(INPUT_RATE * 2 * FRAME_SECONDS)
SILENCE_FRAMES = 15


def post(url: str, key: str, body=None, idempotency_key=None):
    headers = {"Authorization": f"Bearer {key}"}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    if body is not None:
        headers["Content-Type"] = "application/json"
    data = b"" if body is None else json.dumps(body).encode()
    with urlopen(Request(url, data, headers, method="POST"), timeout=45) as response:
        return json.load(response)


def finish(url: str, key: str):
    for attempt in range(6):
        try:
            return post(url, key)
        except HTTPError as err:
            if err.code != 409 or attempt == 5:
                raise
            code = json.load(err)["error"]["code"]
            if code not in {"call_in_progress", "summary_in_progress"}:
                raise
            time.sleep(int(err.headers.get("Retry-After", "2")))


def read_input(path: str) -> bytes:
    with wave.open(path, "rb") as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, INPUT_RATE):
            raise SystemExit("Input must be a mono, signed 16-bit PCM WAV at 16 kHz.")
        if not 0 < source.getnframes() <= INPUT_RATE * 20:
            raise SystemExit("Use a recording of up to 20 seconds with a short spoken prompt.")
        return source.readframes(source.getnframes())


def write_audio(path: str, audio: bytes) -> None:
    with wave.open(path, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(OUTPUT_RATE)
        target.writeframes(audio)


async def send_audio(ws, audio: bytes) -> None:
    for offset in range(0, len(audio), FRAME_BYTES):
        await ws.send(audio[offset:offset + FRAME_BYTES])
        await asyncio.sleep(FRAME_SECONDS)
    for _ in range(SILENCE_FRAMES):
        await ws.send(bytes(FRAME_BYTES))
        await asyncio.sleep(FRAME_SECONDS)


async def receive_until(ws, event_type: str, audio=None) -> dict:
    while True:
        frame = await ws.recv()
        if isinstance(frame, bytes):
            if audio is not None:
                audio.extend(frame)
            continue
        event = json.loads(frame)
        kind = event["type"]
        if kind.endswith(".transcript") and event.get("final"):
            print(f"{kind.split('.')[0]}: {event['text']}", flush=True)
        if audio is not None and kind == "user.speech_started":
            audio.clear()
        if kind == event_type:
            return event
        if kind == "ended":
            raise RuntimeError(f"Call ended before {event_type}: {event['reason']}")


async def realtime(connection: dict, speech: bytes) -> bytes:
    output = bytearray()
    async with connect(connection["url"], open_timeout=10) as ws:
        await ws.send(json.dumps({"type": "auth", "token": connection["token"]}))
        await asyncio.wait_for(receive_until(ws, "ready"), 20)
        # Wait for the opening turn before playing the learner's recording.
        opening = await asyncio.wait_for(receive_until(ws, "response.done"), 30)
        if opening["status"] != "completed":
            raise RuntimeError(f"Opening turn ended with status {opening['status']}.")
        sender = asyncio.create_task(send_audio(ws, speech))
        try:
            reply = await asyncio.wait_for(receive_until(ws, "response.done", output), 60)
            if reply["status"] != "completed":
                raise RuntimeError(f"Voice reply ended with status {reply['status']}.")
        finally:
            if not sender.done():
                sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)
        await ws.send(json.dumps({"type": "hangup"}))
        ended = await asyncio.wait_for(receive_until(ws, "ended"), 15)
        if ended["reason"] == "error":
            raise RuntimeError("The server ended the call with an error.")
    return bytes(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_wav")
    parser.add_argument("output_wav")
    parser.add_argument("--topic", default="在咖啡店点单")
    args = parser.parse_args()

    speech = read_input(args.input_wav)
    key = os.environ["XIAOYU_API_KEY"]
    root = os.environ.get("XIAOYU_API_ROOT", "https://open.ichinese.cn/xiaoyu").rstrip("/")
    created = post(
        f"{root}/v1/calls",
        key,
        {"topic": args.topic, "level": 3, "max_minutes": 2, "summary": True},
        str(uuid.uuid4()),
    )
    call_id = created["call"]["id"]
    print(f"Call: {call_id}", flush=True)
    audio = asyncio.run(realtime(created["connect"], speech))
    write_audio(args.output_wav, audio)
    call = finish(f"{root}/v1/calls/{call_id}/end", key)
    print(json.dumps({"status": call["status"], "summary": call["summary"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
