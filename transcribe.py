"""
Video na audio nu Hindi lakhaan (speech-to-text) - tamara laptop par chale chhe.
Pehli vaar:  pip install faster-whisper
Chalavo:     python transcribe.py
Output:      video_text.txt (aa j folder ma)
"""
import os
import sys

# Python 3.14 + 'truststore' no bug (RecursionError) tadavva: truststore ni jagyae
# saadu SSL context (certifi certificates sathe) aapiye.
import ssl
import types


# Koi e (pip no vendored truststore) ssl.SSLContext ne j badli nakhyo chhe -> asli class shodho
def _original_ssl_context():
    for modname in ("pip._vendor.truststore._api", "truststore._api"):
        try:
            mod = __import__(modname, fromlist=["x"])
            try:
                mod.extract_from_ssl()
            except Exception:
                pass
            orig = getattr(mod, "_original_SSLContext", None)
            if orig is not None:
                return orig
        except Exception:
            pass
    return ssl.SSLContext


_BaseCtx = _original_ssl_context()
ssl.SSLContext = _BaseCtx


class _SafeSSLContext(_BaseCtx):
    def __new__(cls, protocol=ssl.PROTOCOL_TLS_CLIENT, *args, **kwargs):
        return super().__new__(cls, protocol)

    def __init__(self, protocol=ssl.PROTOCOL_TLS_CLIENT, *args, **kwargs):
        try:
            import certifi
            self.load_verify_locations(certifi.where())
        except Exception:
            self.load_default_certs()


_fake = types.ModuleType("truststore")
_fake.SSLContext = _SafeSSLContext
_fake.inject_into_ssl = lambda *a, **k: None
_fake.extract_from_ssl = lambda *a, **k: None
sys.modules["truststore"] = _fake

from faster_whisper import WhisperModel

HERE = os.path.dirname(os.path.abspath(__file__))
# WAV file ne seedhi numpy ma vaancho ('av' package ni jarur nahi)
import wave
import numpy as np
with wave.open(os.path.join(HERE, "video_audio.wav"), "rb") as w:
    audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
print("Model download/load thay chhe (pehli vaar 2-3 minute)...")
model = WhisperModel("small", device="cpu", compute_type="int8")
segs, info = model.transcribe(audio, language="hi", beam_size=5)
out = os.path.join(HERE, "video_text.txt")
with open(out, "w", encoding="utf-8") as f:
    for s in segs:
        line = f"[{int(s.start)//60}:{int(s.start)%60:02d}] {s.text.strip()}"
        print(line)
        f.write(line + "\n")
print("\nPuru. Lakhaan video_text.txt ma save thayu.")
