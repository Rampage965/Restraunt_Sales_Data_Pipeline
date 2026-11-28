"""Sets the owner login password without ever writing the plain password to a file.

Usage (from the project root):
    python scripts/set_password.py

Asks for the password twice (input is hidden), then writes OWNER_PASSWORD_HASH to .env.
Also creates SECRET_KEY in .env if it's missing. Restart the server afterwards.
"""
import os
import re
import secrets
import sys
from getpass import getpass

from werkzeug.security import generate_password_hash

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(ROOT, ".env")
MIN_LENGTH = 10


def set_env_value(text, key, value):
    """Replaces KEY=... in .env text, or appends it. Single quotes stop python-dotenv
    from treating the '$' characters in the hash as variable references."""
    line = f"{key}='{value}'"
    pattern = re.compile(rf"^{key}=.*$", re.MULTILINE)
    if pattern.search(text):
        return pattern.sub(lambda _: line, text)  # lambda: value is literal, not a regex template
    return text + ("" if text.endswith("\n") or not text else "\n") + line + "\n"


def has_value(text, key):
    match = re.search(rf"^{key}=(.*)$", text, re.MULTILINE)
    return bool(match and match.group(1).strip().strip("'\""))


def main():
    password = getpass("New owner password: ")
    if len(password) < MIN_LENGTH:
        sys.exit(f"Password must be at least {MIN_LENGTH} characters. Nothing changed.")
    if getpass("Type it again: ") != password:
        sys.exit("Passwords don't match. Nothing changed.")

    text = open(ENV_PATH).read() if os.path.exists(ENV_PATH) else ""
    text = set_env_value(text, "OWNER_PASSWORD_HASH", generate_password_hash(password))
    if not has_value(text, "SECRET_KEY"):
        text = set_env_value(text, "SECRET_KEY", secrets.token_hex(32))
        print("Created SECRET_KEY.")

    with open(ENV_PATH, "w") as f:
        f.write(text)
    os.chmod(ENV_PATH, 0o600)  # .env holds secrets: readable by your user only
    print(f"Owner password saved to {ENV_PATH}. Restart the server to use it.")


if __name__ == "__main__":
    main()
