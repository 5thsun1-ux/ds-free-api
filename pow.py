"""Proof-of-work solver for DeepSeek's chat completion endpoint.

DeepSeekHashV1 is a custom float64 hash, not Keccak/SHA3-256 (verified
empirically: ``wasm_deepseek_hash_v1("abc")`` matches neither). So the solver
runs DeepSeek's own ``sha3_wasm_bg.wasm`` (official CDN asset, downloaded at
setup time — see README) inside a wasmtime sandbox. The module has no imports,
so it cannot touch files or the network.
"""

from __future__ import annotations

import base64
import json
import struct
from pathlib import Path

import wasmtime

WASM_PATH = Path(__file__).resolve().parent / "sha3_wasm_bg.wasm"


class WasmPow:
    def __init__(self, wasm_path: Path = WASM_PATH):
        self._store = wasmtime.Store()
        module = wasmtime.Module.from_file(self._store.engine, str(wasm_path))
        self._inst = wasmtime.Instance(self._store, module, [])
        exp = self._inst.exports(self._store)
        self._memory = exp["memory"]
        self._solve = exp["wasm_solve"]
        self._hash = exp["wasm_deepseek_hash_v1"]
        self._malloc = exp["__wbindgen_export_0"]
        self._stack = exp["__wbindgen_add_to_stack_pointer"]

    def _write_str(self, text: str) -> tuple[int, int]:
        data = text.encode("utf-8")
        ptr = self._malloc(self._store, len(data), 1)
        base = self._memory.data_ptr(self._store)
        for i, b in enumerate(data):
            base[ptr + i] = b
        return ptr, len(data)

    def hash_v1(self, text: str) -> str:
        """DeepSeekHashV1 hex digest of ``text`` (exposed for testing)."""
        retptr = self._stack(self._store, -16)
        try:
            ptr, ln = self._write_str(text)
            self._hash(self._store, retptr, ptr, ln)
            mem = self._memory.data_ptr(self._store)
            out_ptr, out_len = struct.unpack("<ii", bytes(mem[retptr:retptr + 8]))
            return bytes(mem[out_ptr:out_ptr + out_len]).decode("ascii")
        finally:
            self._stack(self._store, 16)

    def solve(self, challenge: str, prefix: str, difficulty: float) -> int | None:
        """Find w in [0, difficulty] with hash_v1(prefix + str(w)) == challenge."""
        retptr = self._stack(self._store, -16)
        try:
            c_ptr, c_len = self._write_str(challenge)
            p_ptr, p_len = self._write_str(prefix)
            self._solve(self._store, retptr, c_ptr, c_len, p_ptr, p_len, float(difficulty))
            mem = self._memory.data_ptr(self._store)
            status = struct.unpack("<i", bytes(mem[retptr:retptr + 4]))[0]
            value = struct.unpack("<d", bytes(mem[retptr + 8:retptr + 16]))[0]
        finally:
            self._stack(self._store, 16)
        return int(value) if status else None


def solve_challenge(challenge: dict) -> int:
    """Solve a server-issued PoW challenge dict; raise if no answer is found."""
    prefix = f"{challenge['salt']}_{challenge['expire_at']}_"
    answer = WasmPow().solve(challenge["challenge"], prefix, challenge["difficulty"])
    if answer is None:
        raise RuntimeError("PoW solver returned no answer (challenge expired?)")
    return answer


def make_pow_header(challenge: dict, answer: int) -> str:
    payload = {
        "algorithm": challenge["algorithm"],
        "challenge": challenge["challenge"],
        "salt": challenge["salt"],
        "answer": answer,
        "signature": challenge["signature"],
        "target_path": challenge["target_path"],
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(raw).decode("utf-8")
