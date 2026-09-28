#!/bin/sh
# NAS-friendly entrypoint (LinuxServer.io style): run the app as the host user's
# PUID/PGID so downloaded files aren't owned by root, apply the timezone and
# umask, then drop privileges with gosu. The container starts as root so it can
# adjust ids and ownership, then exec's the app as the unprivileged "abc" user.
set -eu

PUID="${PUID:-1000}"
PGID="${PGID:-1000}"
UMASK="${UMASK:-022}"
DL_DIR="${DOWNLOAD_DIR:-/downloads}"
CFG_DIR="${CONFIG_DIR:-/config}"

# --- Timezone (TZ=Europe/London, etc.) ---
if [ -n "${TZ:-}" ] && [ -f "/usr/share/zoneinfo/${TZ}" ]; then
  ln -snf "/usr/share/zoneinfo/${TZ}" /etc/localtime
  echo "${TZ}" > /etc/timezone
fi

umask "${UMASK}"

# --- Map the "abc" user/group onto the host's PUID/PGID (-o allows duplicates) ---
groupmod -o -g "${PGID}" abc 2>/dev/null || groupadd -o -g "${PGID}" abc
usermod -o -u "${PUID}" -g "${PGID}" abc 2>/dev/null \
  || useradd -o -u "${PUID}" -g "${PGID}" -d "${CFG_DIR}" -s /usr/sbin/nologin abc

# --- Make the data dirs writable by that user ---
#   /config is small -> chown -R (also fixes files from an old root-run image).
#   /downloads can be a huge media library -> only touch entries whose owner
#   doesn't match (a stat walk, no rewrite of already-correct files). Folders
#   left behind by an old root-run image or a different PUID otherwise make
#   yt-dlp fail with "[Errno 13] Permission denied" on the first write.
#   Set FIX_DOWNLOAD_PERMS=0 to skip (top-level dir only).
mkdir -p "${DL_DIR}" "${CFG_DIR}"
chown abc:abc "${DL_DIR}"
if [ "${FIX_DOWNLOAD_PERMS:-1}" = "1" ]; then
  echo "[entrypoint] fixing ownership under ${DL_DIR}..."
  find "${DL_DIR}" \( ! -uid "${PUID}" -o ! -gid "${PGID}" \) \
    -exec chown -h abc:abc {} + 2>/dev/null || true
fi
chown -R abc:abc "${CFG_DIR}" 2>/dev/null || true

# --- Keep yt-dlp current ---
# yt-dlp is baked into the image at build time, but YouTube changes often and
# breaks older releases. On a pinned image that shows up as "nothing downloads
# any more", so refresh it on every boot. Best-effort by design: no network, a
# PyPI hiccup or a read-only site-packages must never stop the container from
# starting -- the bundled version is simply kept.
# Set YTDLP_AUTO_UPDATE=0 to stay on whatever the image shipped with.
if [ "${YTDLP_AUTO_UPDATE:-1}" = "1" ]; then
  echo "[entrypoint] refreshing yt-dlp..."
  # Bounded: a NAS that boots without a network must not sit here waiting
  # out pip's default retry budget.
  if pip install --no-cache-dir --disable-pip-version-check -q --retries 1 --timeout 15 -U --pre "yt-dlp[default]"; then
    echo "[entrypoint] yt-dlp $(python -c 'import yt_dlp; print(yt_dlp.version.__version__)' 2>/dev/null || echo unknown)"
  else
    echo "[entrypoint] yt-dlp refresh failed -- keeping the bundled version"
  fi
fi

export HOME="${CFG_DIR}"
echo "[entrypoint] uid=${PUID} gid=${PGID} tz=${TZ:-UTC} umask=${UMASK}"
exec gosu abc "$@"
