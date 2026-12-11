"""PlayCover 测试共用的假 MaaTools 服务端：只实现小助手用到的命令，在本机随机端口监听。"""
import socket
import struct
import threading
import time

import pytest


BUNDLE = "com.miHoYo.hkrpg"


def _recv(conn, size):
    data = b""
    while len(data) < size:
        chunk = conn.recv(size - len(data))
        if not chunk:
            raise ConnectionError
        data += chunk
    return data


def rgbx(color, size=(1280, 720)):
    return bytes((*color, 255)) * (size[0] * size[1])


class FakeMaaTools:
    """只实现小助手用到的命令。frames 依次返回，最后一帧重复。"""

    def __init__(self, *, bundle=BUNDLE, size=(1280, 720), reply=b"OKAY", frames=None, hang_on=(), drop_on=(),
                 scrn_delays=(0.0, 0.0), reply_delay=0.0):
        self.bundle, self.size, self.reply = bundle, size, reply
        # 握手应答前等待这么久，模拟游戏加载或卡顿时端口已开但暂时不应答；测试中途可以修改。
        self.reply_delay = reply_delay
        self.frames = list(frames or [rgbx((10, 20, 30), size)])
        self.hang_on = set(hang_on)
        # 读到这些命令后不应答，直接断开，模拟游戏在处理途中退出。
        self.drop_on = set(drop_on)
        # SCRN 的长度和数据分两次迟到发送。
        self.scrn_delays = scrn_delays
        self.touches = []
        self.terminated = False
        self.connections = []
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self):
        self.server.close()
        for conn in self.connections:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            conn.close()

    def drop_clients(self):
        for conn in self.connections:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            self.connections.append(conn)
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        try:
            if _recv(conn, 4) != b"MAA\x00":
                return
            time.sleep(self.reply_delay)
            conn.sendall(self.reply)
            while True:
                payload = _recv(conn, struct.unpack(">H", _recv(conn, 2))[0])
                command = payload[:4]
                if command in self.hang_on:
                    time.sleep(2)
                    return
                if command == b"TUCH":
                    self.touches.append(struct.unpack(">BHHB", payload[4:10]))
                if command in self.drop_on:
                    return
                if command == b"SIZE":
                    conn.sendall(struct.pack(">HH", *self.size))
                elif command == b"VERN":
                    conn.sendall(struct.pack(">I", 4))
                elif command == b"BNDL":
                    data = self.bundle.encode()
                    conn.sendall(struct.pack(">I", len(data)) + data)
                elif command == b"SCRN":
                    frame = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
                    time.sleep(self.scrn_delays[0])
                    conn.sendall(struct.pack(">I", len(frame)))
                    time.sleep(self.scrn_delays[1])
                    conn.sendall(frame)
                elif command == b"TERM":
                    self.terminated = True
                    return
        except OSError:
            return
        finally:
            conn.close()


@pytest.fixture
def maatools():
    servers = []

    def build(**options):
        server = FakeMaaTools(**options)
        servers.append(server)
        return server

    yield build
    for server in servers:
        server.close()
