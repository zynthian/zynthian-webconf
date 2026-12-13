# -*- coding: utf-8 -*-
# ********************************************************************
# ZYNTHIAN PROJECT: Zynthian Web Configurator
#
# Login Handler
#
# Copyright (C) 2017 Fernando Moyano <jofemodo@zynthian.org>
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
import sys
import asyncio
import logging
import tornado.web

from lib import auth as webauth

# ------------------------------------------------------------------------------
# Login Handler
# ------------------------------------------------------------------------------


class LoginHandler(tornado.web.RequestHandler):

    def get(self, errors=None):
        # Default password => no login (see lib/auth.py)
        if errors is None and webauth.is_default_password():
            self.redirect(webauth.safe_next_url(self.get_argument("next", "")))
            return
        self.render("config.html", info={}, body="login_block.html",
                    title="Login", config=None, errors=errors)

    # One password check at a time. PAM waits ~2s after a wrong password, holding the
    # python GIL: it's checked by a separate process, so webconf isn't blocked meanwhile,
    # and one at a time, so sending many login requests at once doesn't try passwords
    # any faster.
    check_lock = asyncio.Lock()
    check_script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pam_check.py")

    @classmethod
    async def check_password(cls, password):
        """Check the root password with PAM. Returns None if OK, else the error."""
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, cls.check_script, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            _, err = await proc.communicate(password.encode())
        except Exception as e:
            logging.error(f"Can't check password => {e}")
            return "Authentication Failure"
        if proc.returncode == 0:
            return None
        if proc.returncode == 1:
            logging.info(err.decode(errors="replace").strip())
            return "Incorrect Password"
        logging.error(err.decode(errors="replace").strip())
        return "Authentication Failure"

    async def post(self):
        password = self.get_argument("PASSWORD", "")
        async with LoginHandler.check_lock:
            error = await self.check_password(password)
        if error:
            self.get({"PASSWORD": error})
        else:
            self.set_secure_cookie("user", "root", expires_days=3650, httponly=True, samesite="Lax")
            self.redirect(webauth.safe_next_url(self.get_argument("next", "")))


class LogoutHandler(tornado.web.RequestHandler):
    def get(self):
        self.clear_cookie('user')
        self.redirect(webauth.safe_next_url(self.get_argument('next', '/')))
