"""Storage administration CLI retained for deployment runbooks."""

import sys

from modules.ops.interface import storage_admin


if __name__ == "__main__":
    storage_admin.main()
else:
    sys.modules[__name__] = storage_admin
