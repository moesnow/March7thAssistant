"""PlayCover 测试共用的假 MaaTools 服务端：只实现小助手用到的命令，在本机随机端口监听。"""
import selectors
import socket
import struct
import threading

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
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._handlers = []
        self._wake_r, self._wake_w = socket.socketpair()
        try:
            self.server = socket.create_server(("127.0.0.1", 0))
            self.server.setblocking(False)
        except BaseException:
            self._wake_r.close()
            self._wake_w.close()
            raise
        self.port = self.server.getsockname()[1]
        self._server_thread = threading.Thread(target=self._serve, daemon=True)
        self._server_thread.start()

    def _wait(self, seconds):
        return self._stop.wait(seconds) if seconds > 0 else self._stop.is_set()

    def close(self):
        self._stop.set()
        try:
            self._wake_w.send(b"\x00")
        except OSError:
            pass
        # 等 _serve 退出并关闭监听套接字；Linux 上另一线程阻塞在 accept() 时直接 close() 不会立刻停止监听。
        self._server_thread.join(timeout=2)
        for sock in (self._wake_w, self._wake_r, self.server):
            try:
                sock.close()
            except OSError:
                pass
        with self._lock:
            connections = list(self.connections)
            handlers = list(self._handlers)
        for conn in connections:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass
        for thread in handlers:
            thread.join(timeout=2)

    def drop_clients(self):
        with self._lock:
            connections = list(self.connections)
        for conn in connections:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _serve(self):
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(self.server, selectors.EVENT_READ)
                selector.register(self._wake_r, selectors.EVENT_READ)
                while not self._stop.is_set():
                    try:
                        events = selector.select()
                    except (OSError, ValueError):
                        return
                    if self._stop.is_set():
                        return
                    if not any(key.fileobj is self.server for key, _ in events):
                        continue
                    try:
                        conn, _ = self.server.accept()
                    except BlockingIOError:
                        continue
                    except OSError:
                        return
                    conn.setblocking(True)
                    with self._lock:
                        if self._stop.is_set():
                            conn.close()
                            return
                        self.connections.append(conn)
                        thread = threading.Thread(target=self._handle, args=(conn,), daemon=True)
                        self._handlers.append(thread)
                        thread.start()
        finally:
            for sock in (self.server, self._wake_r):
                try:
                    sock.close()
                except OSError:
                    pass

    def _handle(self, conn):
        try:
            if _recv(conn, 4) != b"MAA\x00":
                return
            if self._wait(self.reply_delay):
                return
            conn.sendall(self.reply)
            while not self._stop.is_set():
                payload = _recv(conn, struct.unpack(">H", _recv(conn, 2))[0])
                command = payload[:4]
                if command in self.hang_on:
                    self._stop.wait(2)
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
                    if self._wait(self.scrn_delays[0]):
                        return
                    conn.sendall(struct.pack(">I", len(frame)))
                    if self._wait(self.scrn_delays[1]):
                        return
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
