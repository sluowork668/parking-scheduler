"""Start Parking Agent.

With no command, this checks that the project starts. Task commands save
a local schedule. Scheduler commands dry-run due tasks on this Mac.
Browser preparation stays off unless you opt in, and it does not pay.
"""

import sys

import config


def main(argv: list[str] | None = None) -> int:
    """Start the project, or handle a local task command."""
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        config.load_settings()
        print("Parking Agent initialized successfully!")
        return 0
    from scheduling.cli import main as scheduling_main

    return scheduling_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
