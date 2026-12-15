#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
import os
import sys


def main():
    """Run administrative tasks."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "postman_project.settings")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    # Default runserver to 0.0.0.0:8000 so it is accessible via local IPv4 (ipconfig)
    if len(sys.argv) >= 2 and sys.argv[1] == "runserver":
        has_addr_port = any(not arg.startswith("-") for arg in sys.argv[2:])
        if not has_addr_port:
            sys.argv.append("0.0.0.0:8000")

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
