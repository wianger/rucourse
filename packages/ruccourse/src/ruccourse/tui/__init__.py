"""The full-screen app: `ruccourse` with no subcommand.

Every subcommand stays; this is the front door for a person, not a
replacement for the scriptable CLI.
"""

from .app import RuccourseApp

__all__ = ["RuccourseApp"]
