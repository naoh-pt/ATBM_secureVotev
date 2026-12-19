import base64
import hashlib
import hmac
import json
import secrets

from Crypto.Cipher import AES, PKCS1_OAEP
from Crypto.Hash import SHA256
from Crypto.PublicKey import ECC
from Crypto.Signature import DSS
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


def encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def decode(value: str, *, size: int = 0, maximum: int = 512) -> bytes:
    if not value or len(value) > (maximum * 4 + 2) // 3:
        raise ValueError("Invalid encoding")
    result = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    if encode(result) != value or (size and len(result) != size):
        raise ValueError("Invalid encoding")
    return result


def token_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt if salt is not None else secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2)
    return f"{encode(salt)}.{encode(key)}"


def check_password(password: str, stored: str | None) -> bool:
    if len(password.encode("utf-8")) > 256:
        return False
    salt = decode(stored.partition(".")[0], size=16) if stored else bytes(16)
    computed = hash_password(password, salt)
    return hmac.compare_digest(computed, stored or "")


def device_key(encoded: str) -> bytes:
    key = ECC.import_key(decode(encoded, maximum=120))
    if key.curve != "NIST P-256" or key.has_private():
        raise ValueError("Expected a public P-256 key")
    return key.export_key(format="DER")


def verify_device(public_key: bytes, nonce: bytes, signature: bytes):
    verifier = DSS.new(ECC.import_key(public_key), "fips-186-3", encoding="der")
    verifier.verify(SHA256.new(nonce), signature)


def generate_rsa() -> tuple[bytes, bytes]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    private = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    public = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return private, public


def unpack_ballot(private_key, election_id: str, envelope, *, multiple: bool = False) -> list[str]:
    wrapping = PKCS1_OAEP.new(private_key, hashAlgo=SHA256)
    key = wrapping.decrypt(envelope["wrapped_key"])
    if len(key) != 32:
        raise ValueError("Invalid AES key")
    cipher = AES.new(key, AES.MODE_GCM, nonce=envelope["iv"])
    version = 3 if multiple else 2
    cipher.update(f"secure-vote-ballot-v{version}:{election_id}".encode())
    data = envelope["ciphertext"]
    plaintext = cipher.decrypt_and_verify(data[:-16], data[-16:])
    ballot = json.loads(plaintext)
    field = "candidate_ids" if multiple else "candidate_id"
    if not isinstance(ballot, dict) or set(ballot) != {field}:
        raise ValueError("Invalid ballot format")
    choice = ballot[field]
    if multiple:
        if not isinstance(choice, list) or any(not isinstance(item, str) for item in choice):
            raise ValueError("Invalid candidate IDs")
        return choice
    if choice is not None and not isinstance(choice, str):
        raise ValueError("Invalid candidate ID")
    return [] if choice is None else [choice]
