"""Verify the WASM PoW wrapper with a synthetic challenge.

Builds a target with the module's own hash function at a known answer
(nonce=42), then checks that ``solve`` recovers exactly 42.
"""

from pow import WasmPow

PREFIX = "deadbeef01234567_1780227446451_"
ANSWER = 42


def main() -> None:
    wasm = WasmPow()
    target = wasm.hash_v1(PREFIX + str(ANSWER))
    print(f"target (hash_v1 of prefix+{ANSWER}): {target}")
    got = wasm.solve(target, PREFIX, 1000.0)
    print(f"solve -> {got} (expected {ANSWER})")
    assert got == ANSWER, "WASM solver did not recover the known answer"
    print("PoW solver OK")


if __name__ == "__main__":
    main()
