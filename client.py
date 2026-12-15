import base64
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

class KalshiDemoClient:
    def __init__(self, cfg):
        self.cfg = cfg
        self.base = cfg.base_url
        self._key = None
        if cfg.api_key_id and cfg.private_key_path:
            raw = Path(cfg.private_key_path).expanduser().read_bytes()
            self._key = serialization.load_pem_private_key(raw, password=None)

    def _headers(self, method: str, path: str) -> dict:
        if self._key is None:
            raise RuntimeError("Missing demo API key ID/private key path.")
        ts = str(int(time.time() * 1000))
        # Kalshi request signatures sign timestamp + HTTP method + path (no query).
        message = (ts + method.upper() + path).encode()
        if isinstance(self._key, Ed25519PrivateKey):
            sig = self._key.sign(message)
        elif isinstance(self._key, rsa.RSAPrivateKey):
            sig = self._key.sign(
                message, padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                salt_length=padding.PSS.MAX_LENGTH), hashes.SHA256()
            )
        else:
            raise RuntimeError("Unsupported PEM key type; use a Kalshi-supported RSA or Ed25519 key.")
        return {
            "KALSHI-ACCESS-KEY": self.cfg.api_key_id,
            "KALSHI-ACCESS-TIMESTAMP": ts,
            "KALSHI-ACCESS-SIGNATURE": base64.b64encode(sig).decode(),
        }

    def get(self, path: str, params=None, authenticated=False):
        headers = self._headers("GET", path) if authenticated else {}
        with httpx.Client(timeout=15) as client:
            response = client.get(self.base + path, params=params, headers=headers)
            response.raise_for_status()
            return response.json()
