"""Runs Piper in its own process: python -m friday.piper_worker MODEL LENGTH_SCALE

Reads one JSON string per line; for each, writes sound frames then an empty
frame. A frame is a 4-byte length followed by 16-bit mono samples. The first
frame ever sent is the sample rate, which also means "ready".
"""
import json
import os
import struct
import sys


def main():
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)          # stray library prints must not corrupt the sound
    import onnxruntime
    plain = onnxruntime.SessionOptions

    def small():           # saves ~70 MB of RAM
        o = plain()
        o.enable_cpu_mem_arena = o.enable_mem_pattern = False
        o.intra_op_num_threads = 4
        return o
    onnxruntime.SessionOptions = small
    from piper_tts import PiperVoice, SynthesisConfig

    voice = PiperVoice.load(sys.argv[1])
    config = SynthesisConfig(length_scale=float(sys.argv[2]))

    def send(data: bytes):
        out.write(struct.pack("<I", len(data)) + data)
        out.flush()

    send(struct.pack("<I", voice.config.sample_rate))
    for line in sys.stdin.buffer:
        for chunk in voice.synthesize(json.loads(line), syn_config=config):
            send(chunk.audio_int16_bytes)
        send(b"")


if __name__ == "__main__":
    main()
