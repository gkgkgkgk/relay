"""Start Relay: python -m relay, or run this file directly."""
import sys

if not __package__:
    # Run as a file, Python puts this package's own folder first on the path.
    # Use its parent, so `relay` imports as a package and nothing is shadowed.
    from pathlib import Path
    sys.path[0] = str(Path(__file__).resolve().parent.parent)

if sys.argv[1:]==['--check-runtime']:
    from relay.runtime import check
    sys.exit(check())

from relay.app import main

main()
