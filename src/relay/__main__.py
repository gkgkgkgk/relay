"""Start Relay: python -m relay, or run this file directly."""
if not __package__:
    # Run as a file, Python puts this package's own folder first on the path.
    # Use its parent, so `relay` imports as a package and nothing is shadowed.
    import sys
    from pathlib import Path
    sys.path[0] = str(Path(__file__).resolve().parent.parent)

from relay.app import main

main()
