"""Start Parking Agent.

Browser automation, login, and payment are not implemented yet.
"""

import config


def main() -> None:
    """Load local settings and confirm the project starts."""
    config.load_settings()
    print("Parking Agent initialized successfully!")


if __name__ == "__main__":
    main()
