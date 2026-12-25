"""Smoke test: send one prompt and print the streamed reply.

    .venv\\Scripts\\python.exe chat_once.py "Say hello in one short sentence."
"""

import sys

from client import DeepSeekClient


def main() -> int:
    prompt = sys.argv[1] if len(sys.argv) > 1 else "Say hello in one short sentence."
    client = DeepSeekClient()
    try:
        for kind, text in client.stream_events(prompt):
            if kind == "RESPONSE":
                print(text, end="", flush=True)
        print()
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
