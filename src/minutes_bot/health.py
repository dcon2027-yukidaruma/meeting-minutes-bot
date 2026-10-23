import sys
from datetime import UTC, datetime
from pathlib import Path

from .config import Settings


def main():
    path = Path(Settings().data_dir) / "heartbeat"
    if not path.exists():
        sys.exit(1)
    age = datetime.now(UTC).timestamp() - path.stat().st_mtime
    sys.exit(0 if age < 180 else 1)


if __name__ == "__main__":
    main()
