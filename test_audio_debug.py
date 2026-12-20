#!/usr/bin/env python3
"""Quick audio debug script - run this to test mic level detection."""

import sys

from pulse.audio_io import NativeAudioEngine
import time

levels = []

def on_level(level):
    levels.append(level)
    status = "SILENCE" if level < 0.08 else "SPEECH"
    print(f"[LEVEL] {level:.3f} ({status})")

def on_pcm(b64):
    pass

if __name__ == "__main__":
    engine = NativeAudioEngine()
    print("[DEBUG] Starting microphone test - speak clearly for 5 seconds...")

    ok, err = engine.start_mic(on_pcm, on_level)
    if not ok:
        print(f"[ERROR] {err}")
        sys.exit(1)

    time.sleep(5)
    engine.stop_mic()
    print(f"\n[DEBUG] Max level recorded: {max(levels):.3f}" if levels else "[DEBUG] No level data")