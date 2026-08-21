#!/usr/bin/env python3
"""
CYTHAN MAINNET — JOATT HYBRID EXPERIMENTAL NODE
================================================

Experimental standalone blockchain.

JOATT pipeline:

    block header
        |
        +--> Bitcoin-style SHA256d
        |
        +--> Litecoin-style Scrypt
        |
        +--> BLAKE3-256
        |
        +--> JOATT state
        |
        +--> MINOTAURX experimental stage
        |
        +--> OCTOPUS experimental stage
        |
        +--> QUARK multi-hash stage
        |
        +--> final Scrypt proof-of-work

Network:

    P2P      0.0.0.0:8443
    Control  127.0.0.1:8444

Dependencies:

    pip install blake3 cryptography

Python:

    3.10+
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import signal
import threading
import time
import zlib

from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

from blake3 import blake3
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


# ============================================================
# CONFIGURATION
# ============================================================

NETWORK = "CYTHAN-MAINNET"
VERSION = "2.0.0-JOATT-HYBRID"
CHAIN_ID = "CYTHAN-01"
P2P_PROTOCOL = "CYTHAN/2"

DATA_DIR = Path("data/cythan_mainnet")
CHAIN_FILE = DATA_DIR / "chain.json"
STATE_FILE = DATA_DIR / "state.json"

P2P_HOST = "0.0.0.0"
P2P_PORT = 8443

CONTROL_HOST = "127.0.0.1"
CONTROL_PORT = 8444

TARGET_BLOCK_TIME = 60
BLOCK_INTERVAL = TARGET_BLOCK_TIME
DIFFICULTY_WINDOW = 60

INITIAL_REWARD = 50
HALVING_INTERVAL = 210_000
MAX_MONEY = 10_500_000

# Litecoin-style scrypt parameters.
# These are intentionally small enough for an experimental Python node.
SCRYPT_N = 1024
SCRYPT_R = 1
SCRYPT_P = 1
SCRYPT_DKLEN = 32

INITIAL_TARGET = int(
    "0000ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
    16,
)

MAX_TARGET = INITIAL_TARGET

VECTOR_KEY = b"CYTHAN-MAINNET-V2"

CYTHAN_ADDRESS_VERSION = b"\x3c"

BASE58_ALPHABET = (
    "123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    "abcdefghijkmnopqrstuvwxyz"
)

AES128_KEY = hashlib.sha256(
    b"CYTHAN|AES128|MAINNET|V2"
).digest()[:16]

MINER_ADDRESS = "CYTHAN-MINER"

RUNNING = True


# ============================================================
# SERIALIZATION
# ============================================================

def canonical(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


# ============================================================
# BASIC HASHES
# ============================================================

def sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def double_sha256(data: bytes) -> bytes:
    """
    Bitcoin-style SHA256d.
    """
    return sha256(sha256(data))


def blake3_256(data: bytes) -> bytes:
    return blake3(data).digest(length=32)


def scrypt256(
    data: bytes,
    salt: bytes | None = None,
) -> bytes:

    if salt is None:
        salt = data

    return hashlib.scrypt(
        password=data,
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )


# ============================================================
# BITCOIN / LITECOIN HASH LAYERS
# ============================================================

def bitcoin_hash(data: bytes) -> bytes:
    """
    Bitcoin-style block hashing primitive:
        SHA256(SHA256(data))
    """
    return double_sha256(
        b"BTC|SHA256D|"
        + data
    )


def litecoin_hash(data: bytes) -> bytes:
    """
    Litecoin-style PoW primitive:
        Scrypt(data, data)

    This is a parameterized experimental implementation,
    not a claim of compatibility with Litecoin's production
    network parameters.
    """
    return hashlib.scrypt(
        password=data,
        salt=data,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=32,
    )


# ============================================================
# JOAAT
# ============================================================

def joaat(data: bytes) -> int:

    h = 0

    for byte in data:

        h = (h + byte) & 0xffffffff

        h = (
            h
            + ((h << 10) & 0xffffffff)
        ) & 0xffffffff

        h ^= h >> 6

    h = (
        h
        + ((h << 3) & 0xffffffff)
    ) & 0xffffffff

    h ^= h >> 11

    h = (
        h
        + ((h << 15) & 0xffffffff)
    ) & 0xffffffff

    return h & 0xffffffff


# ============================================================
# CYTHAN VECTOR
# ============================================================

def cythan_vector() -> dict:

    vector = blake3_256(
        b"CYTHAN|VECTOR|"
        + CHAIN_ID.encode()
        + b"|"
        + VECTOR_KEY
    )

    return {
        "vector": vector,
        "joaat": joaat(vector),
    }


# ============================================================
# EXPERIMENTAL MINOTAURX
# ============================================================

def minotaurx(data: bytes) -> bytes:
    """
    Experimental MinotaurX adapter.

    This is NOT a claim to implement any external,
    production MinotaurX consensus algorithm.

    It creates a deterministic chained digest:

        BLAKE3
          |
        SHA256d
          |
        Scrypt
          |
        BLAKE3

    Every stage is domain-separated.
    """

    a = blake3_256(
        b"MINOTAURX|BLAKE3|"
        + data
    )

    b = double_sha256(
        b"MINOTAURX|SHA256D|"
        + a
    )

    c = scrypt256(
        b"MINOTAURX|SCRYPT|"
        + b,
        salt=b"MINOTAURX|SALT|" + a,
    )

    return blake3_256(
        b"MINOTAURX|FINAL|"
        + a
        + b
        + c
    )


# ============================================================
# EXPERIMENTAL OCTOPUS
# ============================================================

def octopus(data: bytes) -> bytes:
    """
    Experimental Octopus adapter.

    Eight deterministic branches are generated from
    the same JOATT input and then folded together.

    This is NOT a standard Octopus PoW implementation.
    """

    branches = []

    for index in range(8):

        tag = (
            b"OCTOPUS|BRANCH|"
            + index.to_bytes(1, "big")
        )

        seed = blake3_256(
            tag
            + data
        )

        if index % 4 == 0:
            branch = double_sha256(seed)

        elif index % 4 == 1:
            branch = scrypt256(
                seed,
                salt=tag,
            )

        elif index % 4 == 2:
            branch = blake3_256(seed)

        else:
            branch = double_sha256(
                scrypt256(
                    seed,
                    salt=tag,
                )
            )

        branches.append(branch)

    accumulator = b""

    for index, branch in enumerate(branches):

        accumulator = blake3_256(
            b"OCTOPUS|FOLD|"
            + index.to_bytes(1, "big")
            + accumulator
            + branch
        )

    return accumulator


# ============================================================
# QUARK
# ============================================================

def quark(data: bytes) -> bytes:
    """
    Deterministic experimental Quark-style multi-hash pipeline.

    The sequence uses:

        BLAKE2b
        SHA256
        SHA512
        SHA3-256
        BLAKE3
        SHA256d

    Branch selection is derived from each preceding digest.

    This is NOT a byte-compatible implementation of a
    production Quark miner.
    """

    state = blake3_256(
        b"QUARK|START|"
        + data
    )

    for round_index in range(9):

        selector = state[0] % 3

        if selector == 0:

            state = hashlib.blake2b(
                b"QUARK|BLAKE2B|"
                + state,
                digest_size=32,
            ).digest()

        elif selector == 1:

            state = hashlib.sha3_256(
                b"QUARK|SHA3|"
                + state
            ).digest()

        else:

            state = sha256(
                b"QUARK|SHA256|"
                + state
            )

        state = blake3_256(
            b"QUARK|ROUND|"
            + round_index.to_bytes(1, "big")
            + state
        )

    return double_sha256(
        b"QUARK|FINAL|"
        + state
    )


# ============================================================
# INTERTWINED JOATT HASH
# ============================================================

def joatt_hybrid(
    payload: bytes,
    previous_state: bytes = b"\x00" * 32,
) -> dict:
    """
    Complete intertwined BTC/LTC + JOATT pipeline.

    BTC:
        SHA256d

    LTC:
        Scrypt

    JOATT:
        BLAKE3 / PBKDF2 / Adler

    Experimental:
        MinotaurX
        Octopus
        Quark
    """

    # --------------------------------------------------------
    # Bitcoin-style branch
    # --------------------------------------------------------

    btc = bitcoin_hash(
        b"JOATT|BTC|"
        + previous_state
        + payload
    )

    # --------------------------------------------------------
    # Litecoin-style branch
    # --------------------------------------------------------

    ltc = litecoin_hash(
        b"JOATT|LTC|"
        + btc
        + payload
    )

    # --------------------------------------------------------
    # JOATT BLAKE3 root
    # --------------------------------------------------------

    b3_state = blake3_256(
        b"JOATT|BLAKE3|"
        + previous_state
        + btc
        + ltc
        + payload
    )

    # --------------------------------------------------------
    # Bitcoin SHA256d root
    # --------------------------------------------------------

    root = double_sha256(
        b"JOATT|ROOT|"
        + b3_state
        + btc
        + ltc
        + payload
    )

    # --------------------------------------------------------
    # PBKDF2
    # --------------------------------------------------------

    pbkdf = hashlib.pbkdf2_hmac(
        "sha512",
        root,
        b"JOATT|PBKDF2|"
        + CHAIN_ID.encode(),
        2048,
        64,
    )

    # --------------------------------------------------------
    # Scrypt
    # --------------------------------------------------------

    scrypt_state = scrypt256(
        b"JOATT|SCRYPT|"
        + pbkdf,
        salt=(
            b"JOATT|SCRYPT|"
            + CHAIN_ID.encode()
        ),
    )

    # --------------------------------------------------------
    # MinotaurX
    # --------------------------------------------------------

    minotaur = minotaurx(
        b"JOATT|MINOTAURX|"
        + b3_state
        + root
        + scrypt_state
    )

    # --------------------------------------------------------
    # Octopus
    # --------------------------------------------------------

    octo = octopus(
        b"JOATT|OCTOPUS|"
        + minotaur
        + ltc
    )

    # --------------------------------------------------------
    # Quark
    # --------------------------------------------------------

    quark_state = quark(
        b"JOATT|QUARK|"
        + octo
        + minotaur
        + root
    )

    # --------------------------------------------------------
    # Mixed state
    # --------------------------------------------------------

    mixed = blake3_256(
        b"JOATT|MIX|"
        + btc
        + ltc
        + b3_state
        + root
        + pbkdf
        + scrypt_state
        + minotaur
        + octo
        + quark_state
    )

    # --------------------------------------------------------
    # Checksum
    # --------------------------------------------------------

    checksum = blake3_256(
        b"JOATT|CHECKSUM|"
        + mixed
        + root
        + quark_state
    )[:4]

    # --------------------------------------------------------
    # 64-bit identifier
    # --------------------------------------------------------

    identifier64 = blake3_256(
        b"JOATT|ID64|"
        + checksum
        + mixed
        + previous_state
    )[:8]

    # --------------------------------------------------------
    # Adler32
    # --------------------------------------------------------

    adler = zlib.adler32(
        mixed
    ) & 0xffffffff

    # --------------------------------------------------------
    # Final 256-bit state
    # --------------------------------------------------------

    state256 = blake3_256(
        b"JOATT|STATE256|"
        + btc
        + ltc
        + b3_state
        + root
        + pbkdf
        + scrypt_state
        + minotaur
        + octo
        + quark_state
        + mixed
        + checksum
        + identifier64
        + adler.to_bytes(4, "big")
    )

    return {
        "bitcoin_sha256d": btc.hex(),
        "litecoin_scrypt": ltc.hex(),
        "blake3": b3_state.hex(),
        "root": root.hex(),
        "pbkdf2": pbkdf.hex(),
        "scrypt": scrypt_state.hex(),
        "minotaurx": minotaur.hex(),
        "octopus": octo.hex(),
        "quark": quark_state.hex(),
        "mix": mixed.hex(),
        "checksum": checksum.hex(),
        "identifier64": identifier64.hex(),
        "adler32": f"{adler:08x}",
        "state256": state256.hex(),
    }


# ============================================================
# FINAL POW
# ============================================================

def hybrid_pow(
    header: bytes,
) -> bytes:
    """
    Final consensus hash.

    BTC + LTC + JOATT experimental stages:

        SHA256d
          |
        Scrypt
          |
        JOATT
          |
        MinotaurX
          |
        Octopus
          |
        Quark
          |
        Scrypt final
    """

    btc = bitcoin_hash(
        b"POW|BTC|"
        + header
    )

    ltc = litecoin_hash(
        b"POW|LTC|"
        + btc
        + header
    )

    state = joatt_hybrid(
        header,
        previous_state=btc,
    )

    minotaur = bytes.fromhex(
        state["minotaurx"]
    )

    octo = bytes.fromhex(
        state["octopus"]
    )

    quark_state = bytes.fromhex(
        state["quark"]
    )

    final_input = (
        b"CYTHAN|HYBRID-POW|"
        + btc
        + ltc
        + minotaur
        + octo
        + quark_state
        + bytes.fromhex(
            state["state256"]
        )
    )

    return scrypt256(
        final_input,
        salt=header,
    )


# ============================================================
# BLOCK
# ============================================================

@dataclass
class Block:

    height: int
    timestamp: int
    previous_hash: str
    transactions: list
    target: str

    cythan_commitment: str
    joatt_state: str
    joatt_identifier: str

    bitcoin_sha256d: str
    litecoin_scrypt: str

    minotaurx: str
    octopus: str
    quark: str

    nonce: int = 0
    hash: str = ""

    def header(self) -> dict:

        return {
            "height": self.height,
            "timestamp": self.timestamp,
            "previous_hash": self.previous_hash,
            "transactions": self.transactions,
            "target": self.target,
            "cythan_commitment":
                self.cythan_commitment,
            "joatt_state":
                self.joatt_state,
            "joatt_identifier":
                self.joatt_identifier,
            "bitcoin_sha256d":
                self.bitcoin_sha256d,
            "litecoin_scrypt":
                self.litecoin_scrypt,
            "minotaurx":
                self.minotaurx,
            "octopus":
                self.octopus,
            "quark":
                self.quark,
            "nonce": self.nonce,
        }

    def hash_bytes(self) -> bytes:

        return hybrid_pow(
            canonical(
                self.header()
            )
        )

    def calculate_hash(self) -> str:

        return self.hash_bytes().hex()

    def mine(self) -> bool:

        target = int(
            self.target,
            16,
        )

        while RUNNING:

            digest = self.hash_bytes()

            value = int.from_bytes(
                digest,
                "big",
            )

            if value <= target:

                self.hash = digest.hex()

                return True

            self.nonce += 1

        return False


# ============================================================
# CYTHANIZE
# ============================================================

def cythanize(
    payload: bytes,
    previous: bytes = b"\x00" * 32,
) -> dict:

    vector_data = cythan_vector()

    vector = vector_data["vector"]
    vector_joaat = vector_data["joaat"]

    joaat_bytes = vector_joaat.to_bytes(
        4,
        "big",
    )

    state = blake3_256(
        b"CYTHAN|STATE|"
        + payload
        + previous
        + vector
        + joaat_bytes
    )

    sha_state = double_sha256(
        b"CYTHAN|SHA256|"
        + state
    )

    scrypt_state = scrypt256(
        b"CYTHAN|SCRYPT|"
        + sha_state
    )

    commitment = blake3_256(
        b"CYTHAN|COMMITMENT|"
        + vector
        + joaat_bytes
        + state
        + sha_state
        + scrypt_state
    )

    return {
        "vector": vector.hex(),
        "joaat": f"{vector_joaat:08x}",
        "state": state.hex(),
        "sha256": sha_state.hex(),
        "scrypt": scrypt_state.hex(),
        "commitment": commitment.hex(),
    }


# ============================================================
# TRANSMOGRIFY
# ============================================================

def transmogrify(
    payload: bytes,
    previous: bytes = b"\x00" * 32,
) -> dict:

    first = cythanize(
        payload,
        previous,
    )

    transformed = canonical({
        "type": "CYTHAN-TRANSMOGRIFICATION",
        "network": NETWORK,
        "chain_id": CHAIN_ID,
        "input": payload.hex(),
        "cythan": first,
    })

    second = cythanize(
        transformed,
        bytes.fromhex(
            first["commitment"]
        ),
    )

    return {
        "type": "TRANSMOGRIFIED-CYTHAN",
        "input": payload.hex(),
        "first": first,
        "final": second,
    }


# ============================================================
# AES AUXILIARY
# ============================================================

def aes128_encrypt(
    plaintext: bytes,
    key: bytes = AES128_KEY,
) -> bytes:

    if len(key) != 16:
        raise ValueError(
            "AES-128 requires a 16-byte key"
        )

    padding = (
        16
        - len(plaintext) % 16
    )

    padded = (
        plaintext
        + bytes([padding]) * padding
    )

    cipher = Cipher(
        algorithms.AES(key),
        modes.ECB(),
    )

    encryptor = cipher.encryptor()

    return (
        encryptor.update(padded)
        + encryptor.finalize()
    )


def aes128_digest(payload: bytes) -> bytes:

    encrypted = aes128_encrypt(payload)

    return blake3_256(
        b"CYTHAN|AES128|DIGEST|"
        + encrypted
    )


# ============================================================
# AUXILIARY 128-BIT DIGEST
# ============================================================

def tiger128_aux(payload: bytes) -> bytes:

    return blake3(
        b"CYTHAN|TIGER128-AUX|"
        + payload
    ).digest(length=16)


# ============================================================
# BASE58
# ============================================================

def base58_encode(data: bytes) -> str:

    number = int.from_bytes(
        data,
        "big",
    )

    encoded = ""

    while number:

        number, remainder = divmod(
            number,
            58,
        )

        encoded = (
            BASE58_ALPHABET[remainder]
            + encoded
        )

    zeroes = (
        len(data)
        - len(data.lstrip(b"\x00"))
    )

    return (
        "1" * zeroes
        + encoded
    )


def base58_decode(value: str) -> bytes:

    number = 0

    for char in value:

        if char not in BASE58_ALPHABET:
            raise ValueError(
                "invalid Base58 character"
            )

        number = (
            number * 58
            + BASE58_ALPHABET.index(char)
        )

    raw = (
        number.to_bytes(
            (number.bit_length() + 7) // 8,
            "big",
        )
        if number
        else b""
    )

    zeroes = (
        len(value)
        - len(value.lstrip("1"))
    )

    return (
        b"\x00" * zeroes
        + raw
    )


# ============================================================
# ADDRESS
# ============================================================

def address_checksum(payload: bytes) -> bytes:

    return blake3_256(
        b"CYTHAN|ADDRESS|"
        + payload
    )[:4]


def address_from_pubkey(
    pubkey: bytes,
) -> str:

    digest = hashlib.sha256(
        pubkey
    ).digest()

    ripemd = hashlib.new(
        "ripemd160"
    )

    ripemd.update(digest)

    key_hash = ripemd.digest()

    payload = (
        CYTHAN_ADDRESS_VERSION
        + key_hash
    )

    return base58_encode(
        payload
        + address_checksum(payload)
    )


def validate_address(
    address: str,
) -> bool:

    try:

        raw = base58_decode(address)

        if len(raw) != 25:
            return False

        payload = raw[:-4]

        if payload[:1] != CYTHAN_ADDRESS_VERSION:
            return False

        return (
            raw[-4:]
            == address_checksum(payload)
        )

    except Exception:

        return False


# ============================================================
# TRANSACTIONS
# ============================================================

def transaction_id(
    transaction: dict,
) -> str:

    body = dict(transaction)

    body.pop("txid", None)

    return double_sha256(
        canonical(body)
    ).hex()


def make_transaction(
    sender: str,
    recipient: str,
    amount: int,
) -> dict:

    if amount <= 0:
        raise ValueError(
            "amount must be positive"
        )

    if not validate_address(recipient):
        raise ValueError(
            "invalid recipient address"
        )

    tx = {
        "sender": sender,
        "recipient": recipient,
        "amount": amount,
        "timestamp": time.time(),
    }

    tx["txid"] = transaction_id(tx)

    return tx


# ============================================================
# BLOCKCHAIN
# ============================================================

class CythanMainnet:

    def __init__(self):

        DATA_DIR.mkdir(
            parents=True,
            exist_ok=True,
        )

        self.chain: list[Block] = []
        self.pending: list[dict] = []

        if CHAIN_FILE.exists():

            self.load()

            if not self.validate():
                raise RuntimeError(
                    "stored chain validation failed"
                )

            print(
                "[CHAIN] mainnet loaded"
            )

        else:

            self.create_genesis()

    @property
    def latest(self) -> Block:
        return self.chain[-1]

    # --------------------------------------------------------
    # DIFFICULTY
    # --------------------------------------------------------

    def current_target(self) -> int:

        if len(self.chain) <= 1:
            return INITIAL_TARGET

        if (
            len(self.chain) - 1
            < DIFFICULTY_WINDOW
        ):
            return int(
                self.latest.target,
                16,
            )

        window = self.chain[
            -DIFFICULTY_WINDOW:
        ]

        actual = (
            window[-1].timestamp
            - window[0].timestamp
        )

        expected = (
            TARGET_BLOCK_TIME
            * (DIFFICULTY_WINDOW - 1)
        )

        actual = max(
            1,
            actual,
        )

        ratio = actual / expected

        ratio = max(
            0.25,
            min(4.0, ratio),
        )

        old_target = int(
            self.latest.target,
            16,
        )

        new_target = int(
            old_target * ratio
        )

        return max(
            1,
            min(
                MAX_TARGET,
                new_target,
            ),
        )

    # --------------------------------------------------------
    # REWARD
    # --------------------------------------------------------

    def block_reward(
        self,
        height: int,
    ) -> int:

        halvings = (
            height
            // HALVING_INTERVAL
        )

        if halvings >= 63:
            return 0

        return INITIAL_REWARD >> halvings

    # --------------------------------------------------------
    # GENESIS
    # --------------------------------------------------------

    def create_genesis(self):

        payload = canonical({
            "network": NETWORK,
            "version": VERSION,
            "chain_id": CHAIN_ID,
            "message":
                "CYTHAN MAINNET GENESIS",
            "timestamp": 0,
            "supply": 0,
            "consensus":
                "JOATT-HYBRID-SCRYPT",
        })

        cythan = cythanize(payload)

        transformed = transmogrify(
            payload,
            bytes.fromhex(
                cythan["commitment"]
            ),
        )

        hybrid = joatt_hybrid(
            canonical(transformed)
        )

        block = Block(
            height=0,
            timestamp=0,
            previous_hash="00" * 32,
            transactions=[{
                "type": "GENESIS",
                "network": NETWORK,
                "chain_id": CHAIN_ID,
                "message":
                    "CYTHAN MAINNET GENESIS",
            }],
            target=f"{INITIAL_TARGET:064x}",
            cythan_commitment=(
                transformed["final"]["commitment"]
            ),
            joatt_state=hybrid["state256"],
            joatt_identifier=(
                hybrid["identifier64"]
            ),
            bitcoin_sha256d=(
                hybrid["bitcoin_sha256d"]
            ),
            litecoin_scrypt=(
                hybrid["litecoin_scrypt"]
            ),
            minotaurx=(
                hybrid["minotaurx"]
            ),
            octopus=(
                hybrid["octopus"]
            ),
            quark=(
                hybrid["quark"]
            ),
        )

        block.hash = block.calculate_hash()

        self.chain = [block]

        self.save()

        self.save_state(hybrid)

        print(
            "[GENESIS]",
            block.hash,
        )

    # --------------------------------------------------------
    # TRANSACTIONS
    # --------------------------------------------------------

    def add_transaction(
        self,
        sender: str,
        recipient: str,
        amount: int,
    ) -> dict:

        tx = make_transaction(
            sender,
            recipient,
            amount,
        )

        self.pending.append(tx)

        return tx

    # --------------------------------------------------------
    # BALANCE
    # --------------------------------------------------------

    def balance(
        self,
        address: str,
    ) -> int:

        total = 0

        for block in self.chain:

            for tx in block.transactions:

                if tx.get("type") == "MINING_REWARD":

                    if (
                        tx.get("recipient")
                        == address
                    ):
                        total += tx["amount"]

                    continue

                if tx.get("sender") == address:
                    total -= tx["amount"]

                if (
                    tx.get("recipient")
                    == address
                ):
                    total += tx["amount"]

        return total

    # --------------------------------------------------------
    # TRANSACTION VALIDATION
    # --------------------------------------------------------

    def validate_transactions(
        self,
        transactions: list,
        height: int,
    ) -> bool:

        reward_count = 0

        for tx in transactions:

            if (
                tx.get("type")
                == "MINING_REWARD"
            ):

                reward_count += 1

                if reward_count > 1:
                    return False

                if tx.get("sender") != NETWORK:
                    return False

                if tx.get("amount") != (
                    self.block_reward(height)
                ):
                    return False

                if not isinstance(
                    tx.get("recipient"),
                    str,
                ):
                    return False

                continue

            sender = tx.get("sender")
            recipient = tx.get("recipient")
            amount = tx.get("amount")

            if not isinstance(
                sender,
                str,
            ):
                return False

            if not isinstance(
                recipient,
                str,
            ):
                return False

            if not validate_address(
                recipient
            ):
                return False

            if not isinstance(
                amount,
                int,
            ):
                return False

            if amount <= 0:
                return False

        return True

    # --------------------------------------------------------
    # STATE
    # --------------------------------------------------------

    def build_state(
        self,
        transactions: list,
    ):

        previous_commitment = (
            bytes.fromhex(
                self.latest.cythan_commitment
            )
        )

        previous_state = (
            bytes.fromhex(
                self.latest.joatt_state
            )
        )

        payload = canonical({
            "height": len(self.chain),
            "previous_hash":
                self.latest.hash,
            "transactions":
                transactions,
            "network": NETWORK,
            "chain_id": CHAIN_ID,
        })

        first = cythanize(
            payload,
            previous_commitment,
        )

        transformed = transmogrify(
            payload,
            bytes.fromhex(
                first["commitment"]
            ),
        )

        state_payload = canonical({
            "transformed": transformed,
            "previous_hash":
                self.latest.hash,
            "height": len(self.chain),
        })

        state = joatt_hybrid(
            state_payload,
            previous_state,
        )

        return (
            transformed["final"],
            state,
        )

    # --------------------------------------------------------
    # MINE
    # --------------------------------------------------------

    def mine_block(self) -> bool:

        height = len(self.chain)

        reward = self.block_reward(
            height
        )

        transactions = list(
            self.pending
        )

        transactions.append({
            "type":
                "MINING_REWARD",
            "sender":
                NETWORK,
            "recipient":
                MINER_ADDRESS,
            "amount":
                reward,
            "timestamp":
                int(time.time()),
        })

        if not self.validate_transactions(
            transactions,
            height,
        ):
            raise RuntimeError(
                "invalid transaction set"
            )

        cythan, state = (
            self.build_state(
                transactions
            )
        )

        payload = canonical({
            "height":
                height,
            "previous_hash":
                self.latest.hash,
            "transactions":
                transactions,
            "cythan":
                cythan,
            "joatt":
                state,
        })

        hybrid = joatt_hybrid(
            payload,
            bytes.fromhex(
                self.latest.joatt_state
            ),
        )

        target = self.current_target()

        block = Block(
            height=height,
            timestamp=int(
                time.time()
            ),
            previous_hash=
                self.latest.hash,
            transactions=
                transactions,
            target=
                f"{target:064x}",
            cythan_commitment=
                cythan["commitment"],
            joatt_state=
                state["state256"],
            joatt_identifier=
                state["identifier64"],
            bitcoin_sha256d=
                hybrid[
                    "bitcoin_sha256d"
                ],
            litecoin_scrypt=
                hybrid[
                    "litecoin_scrypt"
                ],
            minotaurx=
                hybrid["minotaurx"],
            octopus=
                hybrid["octopus"],
            quark=
                hybrid["quark"],
        )

        print()
        print(
            f"[MINING] height={height}"
        )

        print(
            f"[TARGET] {block.target}"
        )

        print(
            f"[REWARD] {reward}"
        )

        started = time.monotonic()

        if not block.mine():
            return False

        elapsed = (
            time.monotonic()
            - started
        )

        self.chain.append(block)
        self.pending.clear()

        self.save()
        self.save_state(state)

        print(
            f"[BLOCK] {block.height}"
        )

        print(
            f"[NONCE] {block.nonce}"
        )

        print(
            f"[TIME] {elapsed:.3f}s"
        )

        print(
            f"[HASH] {block.hash}"
        )

        print(
            f"[BTC] {block.bitcoin_sha256d}"
        )

        print(
            f"[LTC] {block.litecoin_scrypt}"
        )

        print(
            f"[MINOTAURX] {block.minotaurx}"
        )

        print(
            f"[OCTOPUS] {block.octopus}"
        )

        print(
            f"[QUARK] {block.quark}"
        )

        print(
            f"[JOATT-ID64] "
            f"{block.joatt_identifier}"
        )

        return True

    # --------------------------------------------------------
    # VALIDATION
    # --------------------------------------------------------

    def validate(self) -> bool:

        if not self.chain:
            return False

        genesis = self.chain[0]

        if genesis.height != 0:
            return False

        if genesis.previous_hash != (
            "00" * 32
        ):
            return False

        if genesis.hash != (
            genesis.calculate_hash()
        ):
            return False

        for index in range(
            1,
            len(self.chain),
        ):

            current = self.chain[index]
            previous = self.chain[
                index - 1
            ]

            if current.height != index:
                return False

            if (
                current.previous_hash
                != previous.hash
            ):
                return False

            if current.hash != (
                current.calculate_hash()
            ):
                return False

            value = int(
                current.hash,
                16,
            )

            target = int(
                current.target,
                16,
            )

            if value > target:
                return False

            if not self.validate_transactions(
                current.transactions,
                current.height,
            ):
                return False

            if len(
                current.cythan_commitment
            ) != 64:
                return False

            if len(
                current.joatt_state
            ) != 64:
                return False

            if len(
                current.joatt_identifier
            ) != 16:
                return False

            if len(
                current.bitcoin_sha256d
            ) != 64:
                return False

            if len(
                current.litecoin_scrypt
            ) != 64:
                return False

            if len(
                current.minotaurx
            ) != 64:
                return False

            if len(
                current.octopus
            ) != 64:
                return False

            if len(
                current.quark
            ) != 64:
                return False

        return True

    # --------------------------------------------------------
    # SAVE
    # --------------------------------------------------------

    def save(self):

        data = {
            "network":
                NETWORK,
            "version":
                VERSION,
            "chain_id":
                CHAIN_ID,
            "protocol":
                P2P_PROTOCOL,
            "chain": [
                asdict(block)
                for block in self.chain
            ],
        }

        temporary = (
            CHAIN_FILE.with_suffix(
                ".tmp"
            )
        )

        temporary.write_text(
            json.dumps(
                data,
                indent=2,
            ),
            encoding="utf-8",
        )

        temporary.replace(
            CHAIN_FILE
        )

    # --------------------------------------------------------
    # SAVE STATE
    # --------------------------------------------------------

    def save_state(
        self,
        state: dict,
    ):

        data = {
            "network":
                NETWORK,
            "chain_id":
                CHAIN_ID,
            "timestamp":
                time.time(),
            "state":
                state,
        }

        temporary = (
            STATE_FILE.with_suffix(
                ".tmp"
            )
        )

        temporary.write_text(
            json.dumps(
                data,
                indent=2,
            ),
            encoding="utf-8",
        )

        temporary.replace(
            STATE_FILE
        )

    # --------------------------------------------------------
    # LOAD
    # --------------------------------------------------------

    def load(self):

        data = json.loads(
            CHAIN_FILE.read_text(
                encoding="utf-8"
            )
        )

        if data.get(
            "network"
        ) != NETWORK:
            raise RuntimeError(
                "network mismatch"
            )

        if data.get(
            "chain_id"
        ) != CHAIN_ID:
            raise RuntimeError(
                "chain ID mismatch"
            )

        self.chain = [
            Block(**block)
            for block in data["chain"]
        ]


# ============================================================
# NETWORK PROTOCOL
# ============================================================

async def send_json(
    writer,
    data,
):

    message = (
        json.dumps(
            data,
            separators=(",", ":"),
        )
        + "\n"
    )

    writer.write(
        message.encode()
    )

    await writer.drain()


async def handle_peer(
    reader,
    writer,
    chain: CythanMainnet,
):

    peer = writer.get_extra_info(
        "peername"
    )

    print(
        f"[NETWORK] connected: {peer}"
    )

    try:

        while RUNNING:

            line = await (
                reader.readline()
            )

            if not line:
                break

            try:

                request = json.loads(
                    line.decode()
                )

            except Exception:

                await send_json(
                    writer,
                    {
                        "ok": False,
                        "error":
                            "invalid JSON",
                    },
                )

                continue

            command = str(
                request.get(
                    "command",
                    "",
                )
            ).upper()

            if command == "PING":

                await send_json(
                    writer,
                    {
                        "ok": True,
                        "response":
                            "PONG",
                        "network":
                            NETWORK,
                    },
                )

            elif command == "STATUS":

                await send_json(
                    writer,
                    {
                        "ok": True,
                        "network":
                            NETWORK,
                        "version":
                            VERSION,
                        "chain_id":
                            CHAIN_ID,
                        "protocol":
                            P2P_PROTOCOL,
                        "height":
                            len(chain.chain) - 1,
                        "target":
                            f"{chain.current_target():064x}",
                        "reward":
                            chain.block_reward(
                                len(chain.chain)
                            ),
                        "block_time":
                            TARGET_BLOCK_TIME,
                        "pow":
                            "BTC-SHA256D/LTC-SCRYPT/"
                            "MINOTAURX/OCTOPUS/QUARK/SCRYPT",
                        "state":
                            "JOATT-HYBRID",
                    },
                )

            elif command == "GET_BLOCK":

                height = request.get(
                    "height"
                )

                if not isinstance(
                    height,
                    int,
                ):

                    await send_json(
                        writer,
                        {
                            "ok": False,
                            "error":
                                "invalid height",
                        },
                    )

                    continue

                if not (
                    0 <= height
                    < len(chain.chain)
                ):

                    await send_json(
                        writer,
                        {
                            "ok": False,
                            "error":
                                "block not found",
                        },
                    )

                    continue

                await send_json(
                    writer,
                    {
                        "ok": True,
                        "block":
                            asdict(
                                chain.chain[
                                    height
                                ]
                            ),
                    },
                )

            elif command == "GET_CHAIN":

                await send_json(
                    writer,
                    {
                        "ok": True,
                        "height":
                            len(chain.chain) - 1,
                        "chain": [
                            asdict(block)
                            for block in chain.chain
                        ],
                    },
                )

            elif command == "BALANCE":

                address = request.get(
                    "address"
                )

                await send_json(
                    writer,
                    {
                        "ok": True,
                        "address":
                            address,
                        "balance":
                            chain.balance(
                                address
                            )
                        if isinstance(
                            address,
                            str,
                        )
                        else 0,
                    },
                )

            elif command == "VALIDATE_ADDRESS":

                address = request.get(
                    "address"
                )

                await send_json(
                    writer,
                    {
                        "ok": True,
                        "valid":
                            isinstance(
                                address,
                                str,
                            )
                            and validate_address(
                                address
                            ),
                    },
                )

            elif command == "STOP":

                host = (
                    peer[0]
                    if peer
                    else ""
                )

                if host not in (
                    "127.0.0.1",
                    "::1",
                ):

                    await send_json(
                        writer,
                        {
                            "ok": False,
                            "error":
                                "STOP is local-only",
                        },
                    )

                    continue

                await send_json(
                    writer,
                    {
                        "ok": True,
                        "response":
                            "SHUTDOWN",
                    },
                )

                shutdown_network()

                break

            else:

                await send_json(
                    writer,
                    {
                        "ok": False,
                        "error":
                            "unknown command",
                    },
                )

    except (
        ConnectionResetError,
        BrokenPipeError,
        asyncio.IncompleteReadError,
    ):
        pass

    finally:

        writer.close()

        try:
            await writer.wait_closed()
        except Exception:
            pass

        print(
            f"[NETWORK] disconnected: {peer}"
        )


# ============================================================
# NETWORK
# ============================================================

async def network_servers(
    chain: CythanMainnet,
):

    p2p_server = await asyncio.start_server(
        lambda reader, writer:
            handle_peer(
                reader,
                writer,
                chain,
            ),
        P2P_HOST,
        P2P_PORT,
    )

    control_server = await asyncio.start_server(
        lambda reader, writer:
            handle_peer(
                reader,
                writer,
                chain,
            ),
        CONTROL_HOST,
        CONTROL_PORT,
    )

    print(
        f"[P2P] listening "
        f"{P2P_HOST}:{P2P_PORT}"
    )

    print(
        f"[CONTROL] listening "
        f"{CONTROL_HOST}:{CONTROL_PORT}"
    )

    async with (
        p2p_server,
        control_server,
    ):

        while RUNNING:

            await asyncio.sleep(
                0.5
            )


def start_network(
    chain: CythanMainnet,
):

    try:

        asyncio.run(
            network_servers(chain)
        )

    except OSError as error:

        print(
            "[NETWORK ERROR]",
            error,
        )


# ============================================================
# SHUTDOWN
# ============================================================

def shutdown_network(
    signum=None,
    frame=None,
):

    global RUNNING

    if RUNNING:

        print(
            "\n[SHUTDOWN] requested"
        )

    RUNNING = False


signal.signal(
    signal.SIGINT,
    shutdown_network,
)

signal.signal(
    signal.SIGTERM,
    shutdown_network,
)


# ============================================================
# BLOCK SCHEDULER
# ============================================================

def wait_until_next_block(
    block_start: float,
):

    deadline = (
        block_start
        + BLOCK_INTERVAL
    )

    while RUNNING:

        remaining = (
            deadline
            - time.monotonic()
        )

        if remaining <= 0:
            return

        time.sleep(
            min(
                1.0,
                remaining,
            )
        )


# ============================================================
# AUTOMATION
# ============================================================

def automate():

    chain = CythanMainnet()

    network_thread = threading.Thread(
        target=start_network,
        args=(chain,),
        daemon=True,
        name="cythan-network",
    )

    network_thread.start()

    vector = cythan_vector()

    print()
    print("=" * 76)
    print(
        "                 CYTHAN MAINNET"
    )
    print(
        "             JOATT HYBRID ENGINE"
    )
    print("=" * 76)

    print(
        f"Network       : {NETWORK}"
    )

    print(
        f"Version       : {VERSION}"
    )

    print(
        f"Chain ID      : {CHAIN_ID}"
    )

    print(
        f"Protocol      : {P2P_PROTOCOL}"
    )

    print(
        "BTC layer     : SHA256d"
    )

    print(
        "LTC layer     : Scrypt"
    )

    print(
        "JOATT         : BLAKE3/PBKDF2/Scrypt"
    )

    print(
        "MinotaurX     : experimental adapter"
    )

    print(
        "Octopus       : experimental 8-way fold"
    )

    print(
        "Quark         : experimental multi-hash"
    )

    print(
        "Final PoW     : Scrypt"
    )

    print(
        f"Scrypt        : "
        f"N={SCRYPT_N}, "
        f"r={SCRYPT_R}, "
        f"p={SCRYPT_P}"
    )

    print(
        f"Block time    : "
        f"{TARGET_BLOCK_TIME}s"
    )

    print(
        f"Difficulty    : "
        f"{DIFFICULTY_WINDOW} blocks"
    )

    print(
        f"Reward        : "
        f"{INITIAL_REWARD}"
    )

    print(
        f"Halving       : "
        f"{HALVING_INTERVAL}"
    )

    print(
        f"Max supply    : "
        f"{MAX_MONEY}"
    )

    print(
        f"P2P           : "
        f"{P2P_HOST}:{P2P_PORT}"
    )

    print(
        f"Control       : "
        f"{CONTROL_HOST}:{CONTROL_PORT}"
    )

    print(
        f"Data          : "
        f"{DATA_DIR}"
    )

    print(
        f"Vector        : "
        f"{vector['vector'].hex()}"
    )

    print(
        f"JOAAT         : "
        f"{vector['joaat']:08x}"
    )

    print("=" * 76)

    while RUNNING:

        try:

            if not chain.validate():

                raise RuntimeError(
                    "CHAIN VALIDATION FAILED"
                )

            height = (
                len(chain.chain)
                - 1
            )

            print(
                f"\n[VALID] height={height}"
            )

            block_start = (
                time.monotonic()
            )

            success = (
                chain.mine_block()
            )

            if not success:

                if RUNNING:
                    raise RuntimeError(
                        "MINING STOPPED"
                    )

                break

            if not chain.validate():

                raise RuntimeError(
                    "POST-MINING "
                    "VALIDATION FAILED"
                )

            elapsed = (
                time.monotonic()
                - block_start
            )

            print(
                f"[VALID] post-mining "
                f"height="
                f"{len(chain.chain) - 1}"
            )

            print(
                f"[INTERVAL] "
                f"cycle={elapsed:.3f}s "
                f"target="
                f"{BLOCK_INTERVAL}s"
            )

            wait_until_next_block(
                block_start
            )

        except KeyboardInterrupt:

            shutdown_network()
            break

        except Exception as error:

            print(
                "[ERROR]",
                error,
            )

            for _ in range(5):

                if not RUNNING:
                    break

                time.sleep(1)

    try:

        chain.save()

    except Exception as error:

        print(
            "[SAVE ERROR]",
            error,
        )

    print()
    print("=" * 76)
    print(
        "             CYTHAN MAINNET STOPPED"
    )
    print("=" * 76)

    print(
        f"Final height: "
        f"{len(chain.chain) - 1}"
    )


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":
    automate()