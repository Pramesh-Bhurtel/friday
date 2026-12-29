"""Speech to text on the GPU: python -m friday.whisper_worker MODEL_DIR DLL_DIR HINTS

Reads a 4-byte length + 16 kHz 16-bit mono sound, answers with one JSON frame.
Works only in memory and only offline: nothing is saved or sent anywhere.
"""
import json
import os
import struct
import sys
import types


def main():
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    os.environ["HF_HUB_OFFLINE"] = "1"
    sys.modules["av"] = types.ModuleType("av")   # file decoder; not needed here
    os.add_dll_directory(sys.argv[2])
    os.environ["PATH"] = sys.argv[2] + os.pathsep + os.environ["PATH"]
    import numpy as np
    from faster_whisper import WhisperModel

    model = WhisperModel(sys.argv[1], device="cuda", compute_type="float16",
                         cpu_threads=2, num_workers=1, local_files_only=True)

    def hear(sound):
        segments, _ = model.transcribe(
            sound, language="en", beam_size=5, temperature=0.0,  # no random guesses
            condition_on_previous_text=False, word_timestamps=True,
            vad_filter=True, hotwords=sys.argv[3])
        parts = list(segments)
        words = [w for p in parts for w in p.words or []]
        return {"text": " ".join(p.text.strip() for p in parts),
                "logprob": min((p.avg_logprob for p in parts), default=0.0),
                "no_speech": max((p.no_speech_prob for p in parts), default=1.0),
                "repeat": max((p.compression_ratio for p in parts), default=0.0),
                "words": [[w.word.strip(), round(w.probability, 2)] for w in words]}

    def send(value):
        data = json.dumps(value).encode()
        out.write(struct.pack("<I", len(data)) + data)
        out.flush()

    hear(np.random.default_rng(0).normal(0, 0.05, 16000).astype(np.float32))  # warm up
    list(model.transcribe(np.zeros(16000, np.float32), language="en")[0])
    send("ready")
    pipe = sys.stdin.buffer
    while len(head := pipe.read(4)) == 4:
        raw = pipe.read(struct.unpack("<I", head)[0])
        send(hear(np.frombuffer(raw, np.int16).astype(np.float32) / 32768))


if __name__ == "__main__":
    main()
