# -*- coding: utf-8 -*-
# ********************************************************************
# ZYNTHIAN PROJECT: Zynthian Web Configurator
#
# Authentication helpers, shared by all the handlers
#
# Webconf login is the single login for everything it serves: config pages,
# remote page (mockup), noVNC viewers, terminal and every websocket bridge.
# While the system password is the default one ("opensynth"), no login is asked.
#
# ********************************************************************
#
# This program is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License as
# published by the Free Software Foundation; either version 2 of
# the License, or any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# For a full copy of the GNU General Public License see the LICENSE.txt file.
#
# ********************************************************************

import os
import hmac
import ctypes
import hashlib
import ctypes.util
import logging
from urllib.parse import urlencode

import tornado.web

DEFAULT_PASSWORD = "opensynth"
SHADOW_FPATH = "/etc/shadow"
AUTH_USER = "root"
COOKIE_MAX_AGE_DAYS = 5200

# ------------------------------------------------------------------------------
# Default password detection
# ------------------------------------------------------------------------------

_libcrypt = None
_default_cache = (None, False)      # (shadow file stat signature, result)


def _crypt(password, setting):
    global _libcrypt
    if _libcrypt is None:
        _libcrypt = ctypes.CDLL(ctypes.util.find_library("crypt") or "libcrypt.so.1")
        _libcrypt.crypt.restype = ctypes.c_char_p
        _libcrypt.crypt.argtypes = (ctypes.c_char_p, ctypes.c_char_p)
    res = _libcrypt.crypt(password.encode(), setting.encode())
    return res.decode() if res else None


def is_default_password():
    """True if the system (root) password is still the default one.
    The result is cached until /etc/shadow changes (password hashing is slow by design)."""
    global _default_cache
    try:
        st = os.stat(SHADOW_FPATH)
        sig = (st.st_mtime_ns, st.st_size, st.st_ino)
        if sig == _default_cache[0]:
            return _default_cache[1]
        res = False
        with open(SHADOW_FPATH, "r") as fh:
            for line in fh:
                fields = line.split(":")
                if fields[0] == AUTH_USER and len(fields) > 1:
                    phash = fields[1]
                    # Locked ("!...", "*") or empty password => not the default one
                    if phash and phash[0] not in "!*":
                        res = _crypt(DEFAULT_PASSWORD, phash) == phash
                    break
    except Exception as e:
        # Can't tell (not running as root?) => ask for login
        logging.warning(f"Can't check for default password => {e}")
        sig, res = None, False
    _default_cache = (sig, res)
    return res

# ------------------------------------------------------------------------------
# Current user
# ------------------------------------------------------------------------------


_fingerprint_cache = (None, "")     # (shadow file stat signature, fingerprint)


def password_fingerprint():
    """Short hash of the root password hash: it changes when the password changes.
    Cached until /etc/shadow changes."""
    global _fingerprint_cache
    try:
        st = os.stat(SHADOW_FPATH)
        sig = (st.st_mtime_ns, st.st_size, st.st_ino)
        if sig == _fingerprint_cache[0]:
            return _fingerprint_cache[1]
        res = ""
        with open(SHADOW_FPATH, "r") as fh:
            for line in fh:
                fields = line.split(":")
                if fields[0] == AUTH_USER and len(fields) > 1:
                    res = hashlib.sha256(fields[1].encode()).hexdigest()[:16]
                    break
    except Exception as e:
        logging.warning(f"Can't get password fingerprint => {e}")
        sig, res = None, ""
    _fingerprint_cache = (sig, res)
    return res


def make_login_cookie_value():
    """Value of the login cookie. It includes the password fingerprint, so changing the
    password logs out every browser (the cookies were valid for years)."""
    return f"{AUTH_USER}:{password_fingerprint()}"


def get_current_user(handler):
    """Logged user for a request: webconf login cookie, or root while the password is the default one"""
    user = handler.get_secure_cookie("user", max_age_days=COOKIE_MAX_AGE_DAYS)
    if user and hmac.compare_digest(user, make_login_cookie_value().encode()):
        return AUTH_USER.encode()
    if is_default_password():
        return AUTH_USER.encode()
    return None


def safe_next_url(url, default="/"):
    """Only local redirections after login (no "//host" or "scheme://host")"""
    if url and url.startswith("/") and not url.startswith("//") and "\\" not in url:
        return url
    return default


class AuthMixin:
    """For handlers not derived from ZynthianBasicHandler"""

    def get_current_user(self):
        return get_current_user(self)


class WebSocketAuthMixin(AuthMixin):
    """Websockets: refuse the handshake (403) without a webconf login.
    Must go before tornado.websocket.WebSocketHandler in the bases."""

    def prepare(self):
        if not self.current_user:
            raise tornado.web.HTTPError(403)
        return super().prepare()


class AuthStaticFileHandler(AuthMixin, tornado.web.StaticFileHandler):
    """Static files only for logged users: pages redirect to the login page"""

    def prepare(self):
        if not self.current_user:
            if self.request.method in ("GET", "HEAD"):
                self.redirect(self.get_login_url() + "?" + urlencode({"next": self.request.uri}))
                return
            raise tornado.web.HTTPError(403)
        return super().prepare()

# ------------------------------------------------------------------------------
