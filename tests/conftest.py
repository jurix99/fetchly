"""Point the app's CONFIG_DIR and DOWNLOAD_DIR at throwaway temp dirs *before* any app
module is imported, so tests never touch a real /config or /downloads (creating
those at the root of the disk needs admin rights) and db.init() can write freely."""

import os
import tempfile

os.environ.setdefault("CONFIG_DIR", tempfile.mkdtemp(prefix="fetchly-tests-"))
os.environ.setdefault("DOWNLOAD_DIR", tempfile.mkdtemp(prefix="fetchly-tests-dl-"))
