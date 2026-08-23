# -*- coding: utf-8 -*-
"""
Đọc / ghi vùng nhớ PLC **Omron** (NX / NJ / CJ / CS) qua **FINS/TCP** (LAN).

Module này song song với `mitsubishi_plc.py`: dùng socket TCP thuần, KHÔNG cần
cài thư viện ngoài. Lớp bọc dùng trong ứng dụng là `OmronPlcClient` trong
`plc_client.py` (giống `PlcClient` bọc `MitsubishiPLC`).

--- Cấu hình phía PLC (Sysmac Studio, dòng NX/NJ) ---
1. Cổng **EtherNet/IP** tích hợp: đặt IP cho PLC (vd 192.168.1.250).
2. Bật **FINS/TCP** (cổng mặc định **9600**).
3. Với NX/NJ, các vùng nhớ CIO/WR/HR/DM là "bộ nhớ kiểu CJ" — cần cấp phát
   trong phần *Memory Settings for CJ-series Units* rồi khai báo biến có
   **AT specification** (vd biến gán `%D100`, `%W100.05`) thì FINS mới
   đọc/ghi được. Tên menu có thể khác đôi chút tùy phiên bản Sysmac Studio.
4. **Node address** của PLC thường = octet cuối của IP (192.168.1.250 -> 250).
   Ứng dụng tự lấy node qua bước bắt tay nên bình thường KHÔNG cần nhập tay.

--- Cách viết địa chỉ (khác Mitsubishi!) ---
Omron KHÔNG có vùng `M`. Quy tắc: **có dấu chấm = BIT, không chấm = WORD**.

    D100        -> WORD, vùng DM địa chỉ 100          (dùng cho sn_result_reg)
    W100.05     -> BIT,  vùng Work  word 100 bit 5    (dùng cho trig_/done_)
    CIO2.00     -> BIT,  vùng CIO   word 2   bit 0
    H0.01       -> BIT,  vùng Holding
    A100        -> WORD, vùng Auxiliary
    100         -> WORD, mặc định vùng DM (= D100)

Vùng hỗ trợ: `D`(DM) `W`(WR) `H`(HR) `A`(AR) `CIO`. Viết đầy đủ cũng được:
`DM100`, `WR100.05`, `HR0.01`, `AR100`.
"""

import socket
import struct
import threading


# Mã vùng nhớ FINS (CS/CJ/NJ/NX): tên vùng -> (mã truy cập WORD, mã truy cập BIT)
AREA_CODES = {
    "CIO": (0xB0, 0x30),   # Core I/O
    "W":   (0xB1, 0x31),   # Work area
    "H":   (0xB2, 0x32),   # Holding area
    "A":   (0xB3, 0x33),   # Auxiliary area
    "D":   (0x82, 0x02),   # Data Memory (DM)
}

# Cách viết dài -> tên vùng chuẩn ở trên
AREA_ALIASES = {"DM": "D", "WR": "W", "HR": "H", "AR": "A"}

# Mã lệnh FINS
_CMD_MEM_READ = b"\x01\x01"     # Memory Area Read
_CMD_MEM_WRITE = b"\x01\x02"    # Memory Area Write

# Mã lệnh của lớp FINS/TCP (4 byte, big endian)
_TCP_NODE_REQ = 0x00000000      # client xin cấp node address
_TCP_NODE_RESP = 0x00000001     # PLC trả node address
_TCP_FINS_FRAME = 0x00000002    # khung FINS (cả 2 chiều)
_TCP_ERROR = 0x00000003         # PLC báo lỗi tầng FINS/TCP

DEFAULT_PORT = 9600


# ---------------------------------------------------------------------- #
#  Tách địa chỉ "D100" / "W100.05" -> (vùng, word, bit)                   #
# ---------------------------------------------------------------------- #
def parse_device(device):
    """'D100' -> ('D', 100, None);  'W10.05' -> ('W', 10, 5).

    bit = None nghĩa là truy cập theo WORD. Ném ValueError nếu sai cú pháp
    (KHÔNG đoán bừa — sai địa chỉ phải báo rõ để người vận hành sửa Setting).
    """
    raw = device
    d = (device or "").strip().upper().replace(" ", "")
    if not d:
        raise ValueError("Dia chi PLC de trong")

    bit = None
    if "." in d:
        d, bit_str = d.split(".", 1)
        if not bit_str.isdigit():
            raise ValueError("So bit khong hop le: %s" % raw)
        bit = int(bit_str)
        if not 0 <= bit <= 15:
            raise ValueError("So bit phai trong khoang 0..15: %s" % raw)

    i = 0
    while i < len(d) and not d[i].isdigit():
        i += 1
    area = d[:i] or "D"              # không ghi vùng -> mặc định DM
    addr_str = d[i:]
    if not addr_str.isdigit():
        raise ValueError("Dia chi PLC khong hop le: %s" % raw)

    area = AREA_ALIASES.get(area, area)
    if area not in AREA_CODES:
        raise ValueError(
            "Omron khong co vung '%s' (dia chi '%s'). Dung D/W/H/A/CIO — "
            "vd D100 (word), W100.05 hoac CIO2.00 (bit)." % (area, raw))
    return area, int(addr_str), bit


def parse_word_device(device):
    """Như parse_device nhưng BẮT BUỘC là địa chỉ WORD. Trả (vùng, địa chỉ).

    Dùng cho các ô chỉ nhận thanh ghi word (vd `sn_result_reg` phải ghi 1/2).
    """
    area, addr, bit = parse_device(device)
    if bit is not None:
        raise ValueError("'%s' la dia chi BIT (bit %d) — khong doc/ghi duoc theo "
                         "WORD; bo phan '.%02d' neu muon dung ca word"
                         % (device, bit, bit))
    return area, addr


def is_word_device(device):
    """True = địa chỉ WORD (D100, W10), False = BIT (W10.05, CIO2.00).

    Quy tắc Omron: **có '.bit' = BIT, không có = WORD**. Địa chỉ sai cú pháp
    trả về False (coi là bit) — thao tác đọc/ghi sau đó sẽ ném lỗi rõ ràng
    thay vì âm thầm chạy sai.
    """
    try:
        _area, _addr, bit = parse_device(device)
    except ValueError:
        return False
    return bit is None


def _tcp_error_text(code):
    """Diễn giải mã lỗi của lớp FINS/TCP (gợi ý xử lý, không phải bảng đầy đủ)."""
    if code == 0x00000003:
        return "PLC khong ho tro lenh nay"
    if 0x00000020 <= code <= 0x00000025:
        return ("node address bi trung hoac PLC het slot ket noi — thu doi "
                "'Node nguon (FINS)' trong Setting, hoac ngat bot ket noi khac")
    return "xem tai lieu FINS/TCP cua Omron"


class OmronFinsPLC:
    """Kết nối tới PLC Omron qua FINS/TCP (khung nhị phân, TCP).

    Vòng đời giống `MitsubishiPLC`: connect() / close() + thuộc tính `sock`
    (None = chưa kết nối) để lớp bọc biết khi nào phải nối lại.
    """

    def __init__(self, ip, port=DEFAULT_PORT, timeout=3.0, dest_node=0,
                 src_node=0, dest_unit=0, network=0):
        self.ip = ip
        self.port = port
        self.timeout = timeout
        self.dest_node = dest_node & 0xFF      # 0 = lấy từ bắt tay (khuyến nghị)
        self.src_node = src_node & 0xFF        # 0 = để PLC tự cấp
        self.dest_unit = dest_unit & 0xFF      # 0 = CPU
        self.network = network & 0xFF          # 0 = mạng cục bộ
        self.sock = None
        self._sid = 0
        # node thực tế đang dùng (điền sau khi bắt tay)
        self._da1 = self.dest_node
        self._sa1 = self.src_node

    # ------------------------------------------------------------------ #
    #  Kết nối (FINS/TCP phải BẮT TAY xin node address trước)             #
    # ------------------------------------------------------------------ #
    def connect(self):
        # Gán self.sock CHỈ KHI đã nối + bắt tay xong: nối hỏng mà vẫn giữ socket
        # chết thì lớp bọc tưởng là "đang kết nối" và lần sau ghi vào socket hỏng
        # (lỗi nhảy qua lại 'Connection refused' / 'Broken pipe').
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect((self.ip, self.port))
            self.sock = sock
            self._handshake()
        except Exception:                # noqa: BLE001 (nối/bắt tay hỏng -> bỏ socket)
            self.sock = None
            try:
                sock.close()
            except OSError:
                pass
            raise
        return self

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except Exception:            # noqa: BLE001
                pass
            self.sock = None

    def __enter__(self):
        return self.connect()

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def _handshake(self):
        """Xin cấp node address (bắt buộc với FINS/TCP trước mọi khung FINS)."""
        body = struct.pack(">III", _TCP_NODE_REQ, 0, self.src_node)
        self.sock.sendall(b"FINS" + struct.pack(">I", len(body)) + body)

        resp = self._recv_tcp_frame("bat tay")
        cmd, err = struct.unpack(">II", resp[:8])
        if err != 0:
            raise IOError("FINS/TCP tu choi ket noi, ma loi = 0x%08X (%s)"
                          % (err, _tcp_error_text(err)))
        if cmd != _TCP_NODE_RESP:
            raise IOError("FINS/TCP: sai lenh bat tay (nhan 0x%08X, cho 0x%08X)"
                          % (cmd, _TCP_NODE_RESP))
        if len(resp) < 16:
            raise IOError("FINS/TCP: phan hoi bat tay thieu (%d/16 byte)"
                          % len(resp))
        # resp[8:12] = node client được cấp, resp[12:16] = node của PLC
        self._sa1 = resp[11]
        self._da1 = resp[15]
        # Người dùng ép node trong Setting -> ưu tiên giá trị đã nhập
        if self.dest_node:
            self._da1 = self.dest_node
        if self.src_node:
            self._sa1 = self.src_node

    # ------------------------------------------------------------------ #
    #  Gửi / nhận khung                                                   #
    # ------------------------------------------------------------------ #
    def _recv_exact(self, n, what="du lieu"):
        """Đọc ĐỦ n byte (TCP có thể trả về từng phần / phân mảnh)."""
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise IOError("PLC dong ket noi khi doc %s (nhan %d/%d byte: %s)"
                              % (what, len(buf), n, bytes(buf).hex()))
            buf += chunk
        return bytes(buf)

    def _recv_tcp_frame(self, what):
        """Đọc 1 khung FINS/TCP: 'FINS' + độ dài + phần thân. Trả phần thân."""
        head = self._recv_exact(8, "header (%s)" % what)
        magic, length = struct.unpack(">4sI", head)
        if magic != b"FINS":
            raise IOError("Khong phai khung FINS/TCP (nhan %r) — kiem tra lai "
                          "IP/Port va giao thuc PLC" % magic)
        if not 8 <= length <= 4096:
            raise IOError("FINS/TCP: do dai khung sai (%d) khi doc %s"
                          % (length, what))
        return self._recv_exact(length, "body (%s, len=%d)" % (what, length))

    def _send_recv(self, command, params):
        """Bọc lệnh FINS vào khung rồi gửi; trả về dữ liệu sau end code."""
        self._sid = (self._sid + 1) & 0xFF
        sid = self._sid
        # ICF=0x80 (lệnh, cần phản hồi), RSV=0, GCT=0x02
        fins = bytes([0x80, 0x00, 0x02,
                      self.network, self._da1, self.dest_unit,
                      0x00, self._sa1, 0x00,
                      sid]) + command + params
        body = struct.pack(">II", _TCP_FINS_FRAME, 0) + fins
        self.sock.sendall(b"FINS" + struct.pack(">I", len(body)) + body)

        resp = self._recv_tcp_frame("phan hoi")
        cmd, err = struct.unpack(">II", resp[:8])
        if err != 0 or cmd == _TCP_ERROR:
            raise IOError("FINS/TCP bao loi 0x%08X (%s)"
                          % (err, _tcp_error_text(err)))
        if cmd != _TCP_FINS_FRAME:
            raise IOError("FINS/TCP: sai loai khung phan hoi (0x%08X)" % cmd)

        frame = resp[8:]
        # phản hồi: 10 byte header + MRC/SRC (2) + MRES/SRES (2) + dữ liệu
        if len(frame) < 14:
            raise IOError("FINS: phan hoi qua ngan (%d/14 byte)" % len(frame))
        if frame[9] != sid:
            raise IOError("FINS: lech phan hoi (SID nhan %d, cho %d)"
                          % (frame[9], sid))
        mres, sres = frame[12], frame[13]
        if mres or sres:
            raise IOError("PLC tra ve loi FINS, end code = 0x%02X%02X%s"
                          % (mres, sres,
                             " (dia chi ngoai vung cap phat?)"
                             if mres == 0x11 else ""))
        return frame[14:]

    # ------------------------------------------------------------------ #
    #  Đọc / ghi vùng nhớ                                                 #
    # ------------------------------------------------------------------ #
    @staticmethod
    def _params(area, addr, bit, count):
        """Tham số chung của lệnh đọc/ghi: mã vùng + địa chỉ + bit + số lượng."""
        word_code, bit_code = AREA_CODES[area]
        code = bit_code if bit is not None else word_code
        return struct.pack(">BHBH", code, addr, bit or 0, count)

    def read_words(self, device, count=1):
        """Đọc 'count' word liên tiếp từ 'device' (vd 'D100'). Trả list int."""
        area, addr = parse_word_device(device)
        data = self._send_recv(_CMD_MEM_READ, self._params(area, addr, None, count))
        if len(data) < count * 2:
            raise IOError("PLC tra ve thieu du lieu word (%d/%d byte)"
                          % (len(data), count * 2))
        return [struct.unpack(">H", data[i:i + 2])[0]
                for i in range(0, count * 2, 2)]

    def read_word(self, device):
        """Đọc 1 word, trả về số nguyên 0..65535."""
        return self.read_words(device, 1)[0]

    def write_words(self, device, values):
        """Ghi danh sách word vào 'device' liên tiếp. values: int hoặc list."""
        if isinstance(values, int):
            values = [values]
        area, addr = parse_word_device(device)
        payload = b"".join(struct.pack(">H", int(v) & 0xFFFF) for v in values)
        self._send_recv(_CMD_MEM_WRITE,
                        self._params(area, addr, None, len(values)) + payload)
        return True

    def write_word(self, device, value):
        """Ghi 1 word."""
        return self.write_words(device, [value])

    def read_bits(self, device, count=1):
        """Đọc 'count' bit liên tiếp (vd 'W100.05'). Trả list 0/1.

        Địa chỉ KHÔNG có '.bit' -> đọc word, coi giá trị khác 0 là 'bật'
        (giữ đúng cách worker hiểu thanh ghi word dùng làm tín hiệu).
        """
        area, addr, bit = parse_device(device)
        if bit is None:
            return [1 if v else 0 for v in self.read_words(device, count)]
        data = self._send_recv(_CMD_MEM_READ, self._params(area, addr, bit, count))
        if len(data) < count:
            raise IOError("PLC tra ve thieu bit (%d/%d)" % (len(data), count))
        return [1 if b else 0 for b in data[:count]]

    def read_bit(self, device):
        return self.read_bits(device, 1)[0]

    def write_bits(self, device, values):
        """Ghi danh sách bit (0/1). Địa chỉ không có '.bit' -> ghi word 1/0."""
        if isinstance(values, int):
            values = [values]
        area, addr, bit = parse_device(device)
        if bit is None:
            return self.write_words(device, [1 if v else 0 for v in values])
        payload = bytes(1 if v else 0 for v in values)
        self._send_recv(_CMD_MEM_WRITE,
                        self._params(area, addr, bit, len(values)) + payload)
        return True

    def write_bit(self, device, value):
        return self.write_bits(device, [1 if value else 0])
