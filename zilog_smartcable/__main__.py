"""Allow running the CLI via ``python -m zilog_smartcable``."""

import sys

from zilog_smartcable.cli import main

if __name__ == "__main__":
    sys.exit(main())
