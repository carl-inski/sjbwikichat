#!/usr/bin/env python3
"""Startskript: python bot.py"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from zeltlager_bot.main import main  # noqa: E402

if __name__ == "__main__":
    main()
