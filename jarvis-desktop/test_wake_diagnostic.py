"""
Temporary diagnostic test to verify OpenWakeWord detection on live microphone audio.
Tests AB13X first, then Intel fallback, without modifying any core JARVIS files.
"""
import sys
import time
from pathlib import Path

# Add project root to sys.path
PROJECT_DIR = Path(__file__).resolve().parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

import numpy as np
import sounddevice as sd
from openwakeword.model import Model

def find_target_mic():
    devices = sd.query_devices()
    target_idx = None
    chosen_name = "System Default"

    for pref in ["AB13X", "Intel"]:
        for idx, d in enumerate(devices):
            if d.get("max_input_channels", 0) > 0 and pref.lower() in d.get("name", "").lower():
                target_idx = idx
                chosen_name = d["name"]
                break
        if target_idx is not None:
            break

    return target_idx, chosen_name

def main():
    target_idx, chosen_name = find_target_mic()
    print("=" * 60)
    print(f"Selected Microphone : [{target_idx}] {chosen_name}")
    print("Loading 'hey_jarvis' wake model...")
    
    try:
        model = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
    except Exception as e:
        print(f"Error loading model: {e}")
        return

    print("Model loaded successfully.")
    print("-" * 60)
    print("Listening... Say 'Hey Jarvis' clearly into your microphone.")
    print("Running for 20 seconds (or press Ctrl+C to stop)...")
    print("-" * 60)

    detected_count = 0

    def callback(indata, frames, time_info, status):
        nonlocal detected_count
        audio = indata[:, 0] if indata.ndim > 1 else indata
        scores = model.predict(audio)
        score = scores.get("hey_jarvis", 0.0)

        if score >= 0.5:
            detected_count += 1
            print(f"\n>>> [WAKE WORD DETECTED! #{detected_count}] Confidence: {score:.3f} <<<")
        elif score > 0.05:
            # Live feedback showing audio is being heard and processed
            sys.stdout.write(f"\rAudio heard... Current confidence: {score:.3f}   ")
            sys.stdout.flush()

    try:
        with sd.InputStream(
            samplerate=16000,
            channels=1,
            dtype="int16",
            blocksize=1280,
            device=target_idx,
            callback=callback,
        ):
            for _ in range(200):
                time.sleep(0.1)
    except KeyboardInterrupt:
        print("\nTest stopped by user.")
    except Exception as e:
        print(f"\nStream error: {e}")

    print("\n" + "=" * 60)
    print(f"Test completed. Total 'Hey Jarvis' detections: {detected_count}")
    print("=" * 60)

if __name__ == "__main__":
    main()
