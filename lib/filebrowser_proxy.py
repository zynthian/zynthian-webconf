# -*- coding: utf-8 -*-
# ********************************************************************
# ZYNTHIAN PROJECT: Zynthian Web Configurator
#
# File Browser reverse proxy
#
# File Browser listens on localhost only (127.0.0.1:8099, base URL /filebrowser), with
# "proxy" authentication: it trusts the user named in the FILEBROWSER_AUTH_HEADER header.
# Webconf serves it at /filebrowser/ for logged users only and sets that header, so the
# webconf login is the File Browser login. Requests & responses are streamed both ways,
# with backpressure (big uploads / downloads don't pile up in memory).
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

import logging
from urllib.parse import urlencode

import tornado.web
from tornado import httputil
from tornado.tcpclient import TCPClient
from tornado.iostream import StreamClosedError
from tornado.http1connection import HTTP1Connection, HTTP1ConnectionParameters

from lib.auth import AuthMixin

FILEBROWSER_PORT = 8099
FILEBROWSER_PATH = "/filebrowser"
FILEBROWSER_AUTH_HEADER = "X-Webconf-User"   # Must match filebrowser's --auth.header (zynthian-sys filebrowser.sh)
FILEBROWSER_USER = "zynthian"

HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
               "transfer-encoding", "upgrade", FILEBROWSER_AUTH_HEADER.lower()}


class _ResponseDelegate(httputil.HTTPMessageDelegate):
    """Passes File Browser's response to the browser, chunk by chunk"""

    def __init__(self, handler):
        self.handler = handler
        self.started = False

    def headers_received(self, start_line, headers):
        self.started = True
        h = self.handler
        h.set_status(start_line.code, start_line.reason)
        h.clear_header("Content-Type")
        h.clear_header("Server")
        for name, value in headers.get_all():
            if name.lower() not in HOP_HEADERS:
                h.add_header(name, value)

    async def data_received(self, chunk):
        self.handler.write(chunk)
        await self.handler.flush()

    def finish(self):
        pass


@tornado.web.stream_request_body
class FilebrowserProxyHandler(AuthMixin, tornado.web.RequestHandler):

    SUPPORTED_METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")

    conn = None

    async def prepare(self):
        if not self.current_user:
            if self.request.method in ("GET", "HEAD"):
                self.redirect(self.get_login_url() + "?" + urlencode({"next": self.request.uri}))
                return
            raise tornado.web.HTTPError(403)
        try:
            stream = await TCPClient().connect("127.0.0.1", FILEBROWSER_PORT)
        except Exception as e:
            logging.warning(f"File Browser not available => {e}")
            raise tornado.web.HTTPError(502)
        self.conn = HTTP1Connection(stream, True, HTTP1ConnectionParameters(
            no_keep_alive=True, max_body_size=self.request.connection.params.max_body_size or 1 << 40,
            decompress=False))
        headers = httputil.HTTPHeaders()
        for name, value in self.request.headers.get_all():
            if name.lower() not in HOP_HEADERS:
                headers.add(name, value)
        # The only place this header is set: it authenticates the user to File Browser
        headers[FILEBROWSER_AUTH_HEADER] = FILEBROWSER_USER
        headers["X-Forwarded-For"] = self.request.remote_ip
        headers["X-Forwarded-Proto"] = self.request.protocol
        headers["X-Forwarded-Host"] = self.request.host
        headers["Connection"] = "close"
        await self.conn.write_headers(httputil.RequestStartLine(self.request.method, self.request.uri, "HTTP/1.1"),
                                      headers)

    async def data_received(self, chunk):
        if self.conn:
            await self.conn.write(chunk)

    async def proxy(self, *args):
        self.conn.finish()
        delegate = _ResponseDelegate(self)
        try:
            await self.conn.read_response(delegate)
        except (StreamClosedError, httputil.HTTPInputError) as e:
            if not delegate.started:
                logging.warning(f"File Browser proxy error => {e}")
                raise tornado.web.HTTPError(502)
            # Response already started: nothing to do but closing
            self.request.connection.close()
            return
        finally:
            self.conn.close()
        if not self._finished:
            self.finish()

    get = head = post = put = patch = delete = options = proxy

    def on_connection_close(self):
        if self.conn:
            self.conn.close()

    def compute_etag(self):
        # Keep File Browser's caching headers, don't add tornado's
        return None
