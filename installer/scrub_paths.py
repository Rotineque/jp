"""Replace the builder's Windows user name inside compiled programs (Rust panic messages hold source paths) with x's."""

import re
import sys
from pathlib import Path

user = Path.home().name.encode()
for f in Path(sys.argv[1]).iterdir():
    if f.suffix in (".exe", ".dll"):
        data = f.read_bytes()
        new, n = re.subn(rb"(?i)(Users[\\/]+)" + re.escape(user), lambda m: m[1] + b"x" * len(user), data)
        if n:
            f.write_bytes(new)
            print(f"{f.name}: {n} path(s)")
