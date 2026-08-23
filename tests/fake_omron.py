# -*- coding: utf-8 -*-
"""PLC Omron GIẢ (FINS/TCP server) chạy trên localhost — để kiểm thử không cần
phần cứng.

Cài đặt đúng phần giao thức mà `mes_uploader/hardware/omron_fins.py` dùng:
  - bắt tay xin node address (lệnh 0x00000000 / 0x00000001)
  - khung FINS (lệnh 0x00000002) với Memory Area Read (01 01) / Write (01 02)
  - vùng nhớ CIO / W / H / A / D, truy cập theo WORD hoặc theo BIT

Dùng:
    srv = FakeOmronPlc(); srv.start()
    ... kết nối tới ("127.0.0.1", srv.port) ...
    srv.stop()
"""

import socket
import struct
import threading


# mã vùng -> (tên vùng, truy cập theo bit?)
_AREA_BY_CODE = {
    0xB0: ("CIO", False), 0x30: ("CIO", True),
    0xB1: ("W", False),   0x31: ("W", True),
    0xB2: ("H", False),   0x32: ("H", True),
    0xB3: ("A", False),   0x33: ("A", True),
    0x82: ("D", False),   0x02: ("D", True),
}


class FakeOmronPlc(threading.Thread):
    """FINS/TCP server tối giản, giữ vùng nhớ trong 1 dict."""

    def __init__(self, server_node=0x0A, end_code=0x0000, host="127.0.0.1"):
        super().__init__(daemon=True)
        self.server_node = server_node
        self.end_code = end_code          # ép PLC trả mã lỗi (để test nhánh lỗi)
        self.mem = {}                     # (vùng, địa chỉ word) -> giá trị 0..65535
        self.frames = 0                   # số khung FINS đã phục vụ
        self.handshakes = 0               # số lần bắt tay (đếm lần kết nối lại)
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind((host, 0))
        self._srv.listen(8)
        self._srv.settimeout(0.3)
        self.host, self.port = self._srv.getsockname()
        self._stopping = threading.Event()
        self._clients = []
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- #
    def word(self, area, addr):
        with self._lock:
            return self.mem.get((area, addr), 0)

    def set_word(self, area, addr, value):
        with self._lock:
            self.mem[(area, addr)] = int(value) & 0xFFFF

    def set_bit(self, area, addr, bit, value):
        with self._lock:
            cur = self.mem.get((area, addr), 0)
            mask = 1 << bit
            self.mem[(area, addr)] = (cur | mask) if value else (cur & ~mask)

    def get_bit(self, area, addr, bit):
        return (self.word(area, addr) >> bit) & 1

    def drop_clients(self):
        """Cắt mọi kết nối đang mở (mô phỏng mạng/PLC chớp tắt)."""
        with self._lock:
            clients, self._clients = self._clients, []
        for c in clients:
            try:
                c.close()
            except OSError:
                pass

    def stop(self):
        self._stopping.set()
        self.drop_clients()
        try:
            self._srv.close()
        except OSError:
            pass
        self.join(timeout=2.0)

    # ---------------------------------------------------------------- #
    def run(self):
        while not self._stopping.is_set():
            try:
                conn, _addr = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self._lock:
                self._clients.append(conn)
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        conn.settimeout(1.0)
        try:
            while not self._stopping.is_set():
                head = self._recv_exact(conn, 8)
                if head is None:
                    return
                magic, length = struct.unpack(">4sI", head)
                if magic != b"FINS":
                    return
                body = self._recv_exact(conn, length)
                if body is None:
                    return
                reply = self._handle(body)
                if reply is not None:
                    conn.sendall(b"FINS" + struct.pack(">I", len(reply)) + reply)
        except (OSError, socket.timeout):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    @staticmethod
    def _recv_exact(conn, n):
        buf = bytearray()
        while len(buf) < n:
            try:
                chunk = conn.recv(n - len(buf))
            except socket.timeout:
                continue
            if not chunk:
                return None
            buf += chunk
        return bytes(buf)

    # ---------------------------------------------------------------- #
    def _handle(self, body):
        cmd, _err = struct.unpack(">II", body[:8])
        if cmd == 0x00000000:                       # xin node address
            self.handshakes += 1
            want = struct.unpack(">I", body[8:12])[0]
            client_node = want or 0x01
            return struct.pack(">IIII", 0x00000001, 0,
                               client_node, self.server_node)
        if cmd != 0x00000002:                       # lệnh lạ -> báo lỗi FINS/TCP
            return struct.pack(">II", 0x00000003, 0x00000003)

        self.frames += 1
        fins = body[8:]
        dna, da1, da2 = fins[3], fins[4], fins[5]
        sna, sa1, sa2 = fins[6], fins[7], fins[8]
        sid = fins[9]
        mrc, src = fins[10], fins[11]
        params = fins[12:]

        data, mres, sres = b"", (self.end_code >> 8) & 0xFF, self.end_code & 0xFF
        if not self.end_code:
            try:
                data = self._memory_cmd(mrc, src, params)
            except KeyError:
                mres, sres = 0x11, 0x03             # địa chỉ không hợp lệ
            except NotImplementedError:
                mres, sres = 0x04, 0x01             # lệnh không hỗ trợ

        # phản hồi: đảo chiều địa chỉ nguồn/đích, ICF = 0xC0
        resp_fins = bytes([0xC0, 0x00, 0x02, sna, sa1, sa2, dna, da1, da2,
                           sid, mrc, src, mres, sres]) + data
        return struct.pack(">II", 0x00000002, 0) + resp_fins

    def _memory_cmd(self, mrc, src, params):
        if mrc != 0x01 or src not in (0x01, 0x02):
            raise NotImplementedError
        code, addr, bit, count = struct.unpack(">BHBH", params[:6])
        area, by_bit = _AREA_BY_CODE[code]          # KeyError -> mã vùng sai

        if src == 0x01:                             # ĐỌC
            if by_bit:
                return bytes(self.get_bit(area, addr + (bit + i) // 16,
                                          (bit + i) % 16)
                             for i in range(count))
            return b"".join(struct.pack(">H", self.word(area, addr + i))
                            for i in range(count))

        payload = params[6:]                        # GHI
        if by_bit:
            for i in range(count):
                self.set_bit(area, addr + (bit + i) // 16, (bit + i) % 16,
                             payload[i])
        else:
            for i in range(count):
                self.set_word(area, addr + i,
                              struct.unpack(">H", payload[i * 2:i * 2 + 2])[0])
        return b""
