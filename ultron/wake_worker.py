"""Listens for one word: python -m ultron.wake_worker MODEL_DIR

Reads 4-byte length + 16 kHz 16-bit sound, and answers "wake" when it hears
"Friday". Works offline and in memory only: nothing is saved or sent.
A zero length means "forget what you heard so far".
"""
import os
import struct
import sys
import tempfile

# Very sensitive on purpose: the speech recogniser double-checks every trigger.
KEYWORD = "▁F RI DAY :1.5 #0.1 @FRIDAY\n"


def main():
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    import numpy as np
    import sherpa_onnx
    folder = sys.argv[1]
    # The library only takes the keyword as a file. It holds just the word above.
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False) as f:
        f.write(KEYWORD)
    try:
        spotter = sherpa_onnx.KeywordSpotter(
            tokens=f"{folder}/tokens.txt", encoder=f"{folder}/encoder.onnx",
            decoder=f"{folder}/decoder.onnx", joiner=f"{folder}/joiner.onnx",
            keywords_file=f.name, num_threads=1, max_active_paths=16)
    finally:
        os.unlink(f.name)

    def send(data: bytes):
        out.write(struct.pack("<I", len(data)) + data)
        out.flush()

    stream = spotter.create_stream()
    send(b"ready")
    pipe = sys.stdin.buffer
    while len(head := pipe.read(4)) == 4:
        size = struct.unpack("<I", head)[0]
        if not size:
            stream = spotter.create_stream()
            continue
        sound = np.frombuffer(pipe.read(size), np.int16).astype(np.float32) / 32768
        stream.accept_waveform(16000, sound)
        while spotter.is_ready(stream):
            spotter.decode_stream(stream)
            if spotter.get_result(stream):
                spotter.reset_stream(stream)
                send(b"wake")


if __name__ == "__main__":
    main()
