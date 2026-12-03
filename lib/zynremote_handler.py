# -*- coding: utf-8 -*-
# ********************************************************************
# ZYNTHIAN PROJECT: Zynthian Web Configurator
#
# Zynthian Remote: same-origin bridges for the remote page (mockup/zynremote.html)
#
# The remote page talks to several local services. Bridging them through webconf
# makes everything reachable from the page's own origin, so it works the same
# over http (ws://) and https (wss://), with a single certificate:
#
#   /zynremote/config   => JSON describing what this zynthian offers (viewer, audio, ...)
#   /zynws              => websocket of zynthian-ui (ws://localhost:8370): keys, MIDI, LEDs
#   /zynremote/vnc      => VNC server of the display (localhost:5900, x11vnc), for noVNC
#   /zynremote/vnc1     => VNC server of the processor GUIs (display :1, localhost:5901), for noVNC
#   /zynremote/audio/   => MediaMTX (http://localhost:8889): audio stream (WHEP) when available
#
# All of them need the webconf login (lib/auth.py). The VNC bridges authenticate to the VNC
# server themselves (VNC password from /root/.vnc/passwd) and offer no authentication to the
# browser, so the noVNC viewers don't ask for the VNC password once logged into webconf.
#
# Copyright (C) 2026 Fernando Moyano <fernando@zynthian.org>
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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# For a full copy of the GNU General Public License see the LICENSE.txt file.
#
# ********************************************************************

import json
import struct
import asyncio
import logging
import warnings

import tornado.web
import tornado.ioloop
import tornado.websocket
import tornado.httpclient
from tornado.iostream import StreamClosedError
from tornado.tcpclient import TCPClient

from lib.auth import AuthMixin, WebSocketAuthMixin

UI_WS_PORT = 8370       # zynthian-ui websocket server
VNC_PORT = 5900         # x11vnc mirroring the display (vncserver0 service)
KASMVNC_PORT = 8443     # KasmVNC web server (containerized zynthian)
VNC1_PORT = 5901        # VNC server of display :1, the processor GUIs (vncserver1 service, TigerVNC)
KASMVNC1_PORT = 8444    # KasmVNC web server of display :1 (containerized zynthian)
AUDIO_PORT = 8889       # MediaMTX WebRTC/WHEP server
AUDIO_PATH = "zynstream"
VNC_PASSWD_FPATH = "/root/.vnc/passwd"


def port_open(port):
    """True if something listens on the local TCP port.
    Reads the socket tables instead of connecting: VNC servers count a connection closed before
    authenticating as a failure, and TigerVNC blacklists the address (127.0.0.1 => the bridge!)"""
    hexport = f":{port:04X}"
    for fpath in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(fpath) as fh:
                next(fh)
                for line in fh:
                    fields = line.split()
                    # fields[1] = local address:port, fields[3] = state (0A = LISTEN)
                    if fields[3] == "0A" and fields[1].endswith(hexport):
                        return True
        except (OSError, StopIteration, IndexError):
            pass
    return False


def novnc_viewer_url(request, ws_path, resize="remote"):
    """URL of noVNC's own viewer (served by webconf at /novnc/), connected to a webconf VNC bridge.
    host & port are explicit: without them, noVNC resolves "path" relative to /novnc/vnc.html.
    resize: noVNC resize mode ("remote" resizes the remote desktop, "scale" scales it locally)"""
    from urllib.parse import urlencode
    from tornado.httputil import split_host_and_port
    host, port = split_host_and_port(request.host)
    if port is None:
        port = 443 if request.protocol == "https" else 80
    params = {"host": host, "port": port, "encrypt": int(request.protocol == "https"),
              "path": ws_path.lstrip("/"), "autoconnect": 1, "resize": resize, "reconnect": 1}
    return "/novnc/vnc.html?" + urlencode(params)

# ------------------------------------------------------------------------------
# Configuration for the remote page
# ------------------------------------------------------------------------------

class ZynremoteConfigHandler(AuthMixin, tornado.web.RequestHandler):

    @tornado.web.authenticated
    def get(self):
        if port_open(KASMVNC_PORT):
            # KasmVNC has its own web client: the page embeds it (different port, own certificate)
            vnc = "kasm"
        elif port_open(VNC_PORT):
            vnc = "novnc"
        else:
            vnc = None
        # Processor GUIs (display :1): only while enabled in the UI (vncserver1 service)
        if port_open(KASMVNC1_PORT):
            gui_url = f"https://{self.request.host_name}:{KASMVNC1_PORT}/?resize=remote"
        elif port_open(VNC1_PORT):
            gui_url = novnc_viewer_url(self.request, "/zynremote/vnc1")
        else:
            gui_url = None
        config = {
            "vnc": vnc,
            "gui_url": gui_url,
            "kasm_url": f"https://{self.request.host_name}:{KASMVNC_PORT}/?resize=scale",
            "novnc_path": "/zynremote/vnc",
            "ws_path": "/zynws",
            "ws": port_open(UI_WS_PORT),
            "audio_path": f"/zynremote/audio/{AUDIO_PATH}/?muted=false" if port_open(AUDIO_PORT) else None
        }
        self.set_header("Content-Type", "application/json")
        self.set_header("Cache-Control", "no-store")
        self.write(json.dumps(config))


# ------------------------------------------------------------------------------
# Websocket bridge to zynthian-ui
# ------------------------------------------------------------------------------

class ZynremoteUIWebSocketBridge(WebSocketAuthMixin, tornado.websocket.WebSocketHandler):
    """Browser websocket <=> zynthian-ui websocket server, message by message"""

    upstream = None

    async def open(self):
        try:
            self.upstream = await tornado.websocket.websocket_connect(f"ws://127.0.0.1:{UI_WS_PORT}")
        except Exception as e:
            logging.warning(f"Zynremote: can't connect to the UI websocket => {e}")
            self.close(1011, "UI websocket not available")
            return
        tornado.ioloop.IOLoop.current().spawn_callback(self.pump_upstream)

    async def pump_upstream(self):
        upstream = self.upstream
        while True:
            msg = await upstream.read_message()
            if msg is None:
                break
            try:
                await self.write_message(msg, binary=isinstance(msg, bytes))
            except tornado.websocket.WebSocketClosedError:
                break
        upstream.close()
        self.close()

    def on_message(self, message):
        if self.upstream:
            self.upstream.write_message(message, binary=isinstance(message, bytes))

    def on_close(self):
        if self.upstream:
            self.upstream.close()
            self.upstream = None


# ------------------------------------------------------------------------------
# VNC authentication (RFB "VNC Authentication": DES of a 16 bytes challenge)
# ------------------------------------------------------------------------------

RFB_SEC_NONE = 1
RFB_SEC_VNCAUTH = 2
RFB_SEC_VENCRYPT = 19
# Fixed key used by vncpasswd to obfuscate the password file (same in all VNC implementations)
VNC_PASSWD_KEY = bytes([23, 82, 107, 6, 35, 78, 88, 7])


def _vnc_des_key(key):
    """VNC's DES (d3des) takes the key bits in reverse order, compared to standard DES"""
    return bytes(int(f"{b:08b}"[::-1], 2) for b in key.ljust(8, b"\0")[:8])


def _des_ecb(key, data, encrypt=True):
    """Single DES (= TripleDES with a 8 bytes key), as needed by the VNC protocol"""
    from cryptography.hazmat.primitives.ciphers import Cipher, modes
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
        except ImportError:
            from cryptography.hazmat.primitives.ciphers.algorithms import TripleDES
        cipher = Cipher(TripleDES(key), modes.ECB())
    op = cipher.encryptor() if encrypt else cipher.decryptor()
    return op.update(data) + op.finalize()


def read_vnc_password(fpath=VNC_PASSWD_FPATH):
    """VNC password (bytes, up to 8) from a vncpasswd file, or None if not available"""
    try:
        with open(fpath, "rb") as fh:
            data = fh.read(8)
        if len(data) < 8:
            return None
        return _des_ecb(_vnc_des_key(VNC_PASSWD_KEY), data, encrypt=False).split(b"\0", 1)[0]
    except Exception as e:
        logging.warning(f"Zynremote: can't read the VNC password => {e}")
        return None


def vnc_auth_response(password, challenge):
    key = _vnc_des_key(password)
    return _des_ecb(key, challenge[:8]) + _des_ecb(key, challenge[8:16])


class VNCHandshakeError(Exception):
    pass


async def vnc_server_handshake(stream, password):
    """RFB 3.8 (or 3.3) handshake with the VNC server, up to a successful SecurityResult.
    The next message expected by the server is ClientInit, sent by the browser."""

    async def read_reason():
        reason_len = struct.unpack(">I", await stream.read_bytes(4))[0]
        return (await stream.read_bytes(min(reason_len, 4096))).decode(errors="replace")

    version = await stream.read_bytes(12)
    if not version.startswith(b"RFB 003."):
        raise VNCHandshakeError(f"unsupported server version {version!r}")
    if version[8:11] < b"007":
        # RFB 3.3: the server chooses the security type (TigerVNC uses it to report errors)
        await stream.write(b"RFB 003.003\n")
        sec = struct.unpack(">I", await stream.read_bytes(4))[0]
        if sec == 0:
            raise VNCHandshakeError(await read_reason())
        if sec == RFB_SEC_NONE:
            return
        if sec != RFB_SEC_VNCAUTH or password is None:
            raise VNCHandshakeError(f"unsupported security type {sec}")
        challenge = await stream.read_bytes(16)
        await stream.write(vnc_auth_response(password, challenge))
        if struct.unpack(">I", await stream.read_bytes(4))[0] != 0:
            raise VNCHandshakeError("authentication failed")
        return
    await stream.write(b"RFB 003.008\n")
    n = (await stream.read_bytes(1))[0]
    if n == 0:
        raise VNCHandshakeError(await read_reason())
    types = list(await stream.read_bytes(n))
    if RFB_SEC_NONE in types:
        sec = RFB_SEC_NONE
        await stream.write(bytes([sec]))
    elif RFB_SEC_VNCAUTH in types:
        sec = RFB_SEC_VNCAUTH
        await stream.write(bytes([sec]))
    elif RFB_SEC_VENCRYPT in types:
        # TigerVNC: VeNCrypt 0.2, with the plain VNC Authentication (or None) subtype
        await stream.write(bytes([RFB_SEC_VENCRYPT]))
        if await stream.read_bytes(2) != b"\x00\x02":
            raise VNCHandshakeError("unsupported VeNCrypt version")
        await stream.write(b"\x00\x02")
        if (await stream.read_bytes(1))[0] != 0:
            raise VNCHandshakeError("VeNCrypt version refused")
        n = (await stream.read_bytes(1))[0]
        subtypes = struct.unpack(f">{n}I", await stream.read_bytes(4 * n))
        for sec in (RFB_SEC_NONE, RFB_SEC_VNCAUTH):
            if sec in subtypes:
                break
        else:
            raise VNCHandshakeError(f"no supported VeNCrypt subtype in {subtypes}")
        await stream.write(struct.pack(">I", sec))
    else:
        raise VNCHandshakeError(f"no supported security type in {types}")
    if sec == RFB_SEC_VNCAUTH:
        if password is None:
            raise VNCHandshakeError("VNC password not available")
        challenge = await stream.read_bytes(16)
        await stream.write(vnc_auth_response(password, challenge))
    if struct.unpack(">I", await stream.read_bytes(4))[0] != 0:
        try:
            reason = await read_reason()
        except Exception:
            reason = ""
        raise VNCHandshakeError(f"authentication failed: {reason}")

# ------------------------------------------------------------------------------
# Websocket <=> TCP bridge to the VNC server (like websockify)
# ------------------------------------------------------------------------------


class ZynremoteVNCBridge(WebSocketAuthMixin, tornado.websocket.WebSocketHandler):
    """noVNC (binary websocket) <=> VNC server (TCP).
    The bridge does the VNC authentication with the server and offers "None" to the browser,
    which is already authenticated by webconf."""

    stream = None

    def initialize(self, port=VNC_PORT):
        self.vnc_port = port
        self.handshaking = True
        self.client_buf = bytearray()
        self.client_data = asyncio.Event()

    def select_subprotocol(self, subprotocols):
        return "binary" if "binary" in subprotocols else None

    async def open(self):
        # Don't wait here: on_message is not called until open() returns, and the handshake needs it
        tornado.ioloop.IOLoop.current().spawn_callback(self.run)

    async def read_client(self, n):
        while len(self.client_buf) < n:
            if self.ws_connection is None:
                raise StreamClosedError()
            self.client_data.clear()
            await self.client_data.wait()
        data = bytes(self.client_buf[:n])
        del self.client_buf[:n]
        return data

    async def client_handshake(self):
        """RFB 3.8 handshake with the browser, offering only security type None"""
        await self.write_message(b"RFB 003.008\n", binary=True)
        version = await self.read_client(12)
        if not version.startswith(b"RFB 003.") or version[8:11] < b"008":
            raise VNCHandshakeError(f"unsupported client version {version!r}")
        await self.write_message(bytes([1, RFB_SEC_NONE]), binary=True)
        if (await self.read_client(1))[0] != RFB_SEC_NONE:
            raise VNCHandshakeError("client didn't choose security type None")
        await self.write_message(struct.pack(">I", 0), binary=True)

    async def run(self):
        try:
            self.stream = await TCPClient().connect("127.0.0.1", self.vnc_port)
            self.stream.set_nodelay(True)
        except Exception as e:
            logging.warning(f"Zynremote: can't connect to the VNC server => {e}")
            self.close(1011, "VNC server not available")
            return
        try:
            await asyncio.wait_for(vnc_server_handshake(self.stream, read_vnc_password()), 10)
            await asyncio.wait_for(self.client_handshake(), 10)
        except (StreamClosedError, tornado.websocket.WebSocketClosedError):
            self.on_close()
            return
        except Exception as e:
            logging.warning(f"Zynremote: VNC handshake failed (port {self.vnc_port}) => {e!r}")
            self.close(1011, "VNC handshake failed")
            self.on_close()
            return
        # From here, a transparent bridge (ClientInit onwards)
        self.handshaking = False
        if self.client_buf:
            data = bytes(self.client_buf)
            self.client_buf.clear()
            await self.stream.write(data)
        await self.pump_vnc()

    async def pump_vnc(self):
        stream = self.stream
        try:
            while True:
                data = await stream.read_bytes(65536, partial=True)
                # Wait until sent: keeps the buffering bounded if the browser is slow
                await self.write_message(data, binary=True)
        except (StreamClosedError, tornado.websocket.WebSocketClosedError):
            pass
        stream.close()
        self.close()

    async def on_message(self, message):
        data = message if isinstance(message, bytes) else message.encode()
        if self.handshaking:
            self.client_buf += data
            self.client_data.set()
        elif self.stream:
            try:
                await self.stream.write(data)
            except StreamClosedError:
                self.close()

    def on_close(self):
        self.client_data.set()
        if self.stream:
            self.stream.close()
            self.stream = None


# ------------------------------------------------------------------------------
# HTTP proxy to MediaMTX (WHEP signaling + reader page). Media goes by WebRTC (UDP), not here.
# ------------------------------------------------------------------------------

class ZynremoteAudioProxy(AuthMixin, tornado.web.RequestHandler):

    SUPPORTED_METHODS = ("GET", "POST", "PATCH", "DELETE", "OPTIONS")
    PREFIX = "/zynremote/audio"
    REQ_HEADERS = ("Content-Type", "If-Match", "Accept", "Authorization")
    RESP_HEADERS = ("Content-Type", "ETag", "Link", "Accept-Patch", "Cache-Control",
                    "Access-Control-Allow-Origin", "Access-Control-Allow-Methods",
                    "Access-Control-Allow-Headers", "Access-Control-Expose-Headers")

    def prepare(self):
        if not self.current_user:
            raise tornado.web.HTTPError(403)

    async def proxy(self, path):
        url = f"http://127.0.0.1:{AUDIO_PORT}/{path}"
        if self.request.query:
            url += "?" + self.request.query
        headers = {h: self.request.headers[h] for h in self.REQ_HEADERS if h in self.request.headers}
        body = self.request.body if self.request.method in ("POST", "PATCH") else None
        try:
            resp = await tornado.httpclient.AsyncHTTPClient().fetch(
                url, method=self.request.method, headers=headers, body=body,
                follow_redirects=False, raise_error=False, allow_nonstandard_methods=True,
                request_timeout=10)
        except Exception as e:
            logging.warning(f"Zynremote: audio server not available => {e}")
            self.set_status(502)
            return
        if resp.code == 599:
            self.set_status(502)
            return
        self.set_status(resp.code, resp.reason)
        for h in self.RESP_HEADERS:
            if h in resp.headers:
                self.set_header(h, resp.headers[h])
        # WHEP session URL (absolute path) => keep it under this proxy
        location = resp.headers.get("Location")
        if location:
            self.set_header("Location", self.PREFIX + location if location.startswith("/") else location)
        if resp.body and resp.code not in (204, 304):
            self.write(resp.body)

    async def get(self, path):
        await self.proxy(path)

    async def post(self, path):
        await self.proxy(path)

    async def patch(self, path):
        await self.proxy(path)

    async def delete(self, path):
        await self.proxy(path)

    async def options(self, path):
        await self.proxy(path)
