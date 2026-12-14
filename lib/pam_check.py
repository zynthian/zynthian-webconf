#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# ********************************************************************
# ZYNTHIAN PROJECT: Zynthian Web Configurator
#
# Root password check with PAM, run as a separate process by the login
# handler: PAM waits ~2s after a wrong password, holding the python GIL,
# which would block webconf for everybody meanwhile.
#
# Reads the password from stdin. Exit status: 0 => OK, 1 => incorrect
# password, 2 => authentication failure (error).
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

import sys
import PAM

AUTH_USER = "root"


def check_password(password):
    def pam_conv(auth, query_list, userData):
        resp = []
        for query, qtype in query_list:
            if qtype in (PAM.PAM_PROMPT_ECHO_ON, PAM.PAM_PROMPT_ECHO_OFF):
                resp.append((password, 0))
            elif qtype in (PAM.PAM_PROMPT_ERROR_MSG, PAM.PAM_PROMPT_TEXT_INFO):
                print(query, file=sys.stderr)
                resp.append(('', 0))
            else:
                return None
        return resp

    auth = PAM.pam()
    auth.start("passwd")
    auth.set_item(PAM.PAM_USER, AUTH_USER)
    auth.set_item(PAM.PAM_CONV, pam_conv)
    try:
        auth.authenticate()
        auth.acct_mgmt()
    except PAM.error as e:
        print(f"Incorrect password => {e}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"Authentication failure => {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(check_password(sys.stdin.read()))
