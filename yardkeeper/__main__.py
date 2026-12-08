# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

import os
import sys

if not __package__:  # run by file path, as agent settings do: find the package beside this file
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from yardkeeper.cli import main

sys.exit(main())
