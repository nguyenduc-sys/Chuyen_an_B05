# -*- coding: utf-8 -*-
"""Kiểm thử kết nối PLC Omron (FINS/TCP) — KHÔNG cần PLC thật, KHÔNG cần Qt.

Chạy:  python -m tests.test_omron_plc

Gồm 10 nhóm:
   1. Cách viết địa chỉ Omron (bit '.' / word) + báo lỗi khi viết sai.
   2. Đọc/ghi word & bit qua FINS/TCP với 1 PLC Omron GIẢ (tests/fake_omron.py).
   3. PLC trả end code lỗi -> báo lỗi kèm mã.
   4. Tự kết nối lại khi mạng/PLC chớp tắt.
   5. Cấu hình: chọn giao thức, lưu/nạp, tương thích config.json cũ.
   6. LƯU TRÌNH 1 BÊN chạy y nguyên với địa chỉ kiểu Omron (PLC giả lập).
   7. Lưu trình với địa chỉ Mitsubishi — đường cũ không được hỏng.
   8. LƯU TRÌNH chạy qua SOCKET FINS THẬT (đủ 2 đầu -> POST 1 lần).
   9. PLC chết -> không sập app, nhật ký không phình.
  10. Chọn Omron nhưng quên đổi địa chỉ 'M100' -> báo lỗi rõ, không treo.
"""

import datetime
import os
import shutil
import tempfile
import time

from mes_uploader import mes_api
from mes_uploader.config import AppConfig, MaterialConfig, load_config, save_config
from mes_uploader.core.side_worker import SideWorker, ST_WAIT_SCAN
from mes_uploader.hardware import omron_fins
from mes_uploader.hardware.plc_client import (
    MockPlcClient, OmronPlcClient, is_word_for, make_shared_plc)

from .fake_omron import FakeOmronPlc


_fails = []


def check(label, cond, extra=""):
    tail = (" " + str(extra)) if extra else ""
    print(("  [OK]   " if cond else "  [FAIL] ") + label + tail)
    if not cond:
        _fails.append(label)


def expect_error(label, fn, want_type, want_text=None):
    try:
        fn()
    except want_type as ex:
        ok = want_text is None or want_text.lower() in str(ex).lower()
        check(label, ok, "-> %s" % ex)
        return
    except Exception as ex:                      # noqa: BLE001
        check(label, False, "-> sai loai loi: %r" % ex)
        return
    check(label, False, "-> khong nem loi")


# ---------------------------------------------------------------------- #
#  1. Cách viết địa chỉ                                                   #
# ---------------------------------------------------------------------- #
def test_address():
    print("\n1) Cach viet dia chi Omron")
    for dev, want in (("D100", ("D", 100, None)),
                      ("d100", ("D", 100, None)),
                      ("DM100", ("D", 100, None)),
                      ("W100.05", ("W", 100, 5)),
                      ("WR100.5", ("W", 100, 5)),
                      ("CIO2.00", ("CIO", 2, 0)),
                      ("H0.15", ("H", 0, 15)),
                      ("A100", ("A", 100, None)),
                      ("100", ("D", 100, None)),
                      ("W 100.05", ("W", 100, 5))):
        got = omron_fins.parse_device(dev)
        check("parse %-10s -> %s" % (dev, want), got == want, "" if got == want else "got %s" % (got,))

    for dev, want_word in (("D100", True), ("W100", True), ("CIO2", True),
                           ("W100.05", False), ("CIO2.00", False), ("D100.00", False)):
        check("is_word %-10s = %s" % (dev, want_word),
              omron_fins.is_word_device(dev) is want_word)

    expect_error("dia chi 'M100' (Mitsubishi) bao loi ro rang",
                 lambda: omron_fins.parse_device("M100"), ValueError, "khong co vung")
    expect_error("bit > 15 bao loi",
                 lambda: omron_fins.parse_device("W10.16"), ValueError, "0..15")
    expect_error("dia chi rong bao loi",
                 lambda: omron_fins.parse_device("  "), ValueError)
    expect_error("dia chi 'DX' bao loi",
                 lambda: omron_fins.parse_device("DX"), ValueError)
    # địa chỉ sai -> is_word trả False (coi là bit) chứ KHÔNG được nổ
    check("is_word('M100') khong nem loi", omron_fins.is_word_device("M100") is False)


# ---------------------------------------------------------------------- #
#  2. Đọc / ghi qua FINS/TCP                                              #
# ---------------------------------------------------------------------- #
def test_io():
    print("\n2) Doc/ghi word & bit qua FINS/TCP (PLC Omron gia)")
    srv = FakeOmronPlc(); srv.start()
    cli = OmronPlcClient("127.0.0.1", srv.port, timeout=2.0)
    try:
        cli.connect()
        check("connect + bat tay", cli.is_connected)
        check("bat tay dung 1 lan", srv.handshakes == 1, "(%d)" % srv.handshakes)

        srv.set_word("D", 100, 1234)
        check("read_word D100 = 1234", cli.read_word("D100") == 1234)

        cli.write_word("D200", 4321)
        check("write_word D200 -> PLC thay 4321", srv.word("D", 200) == 4321)

        cli.write_word("D201", 2)               # giá trị 'NG' của sn_result_reg
        check("write_word D201 = 2 (ket qua SN NG)", srv.word("D", 201) == 2)

        srv.set_bit("W", 100, 5, 1)
        check("read_bit W100.05 = 1", cli.read_bit("W100.05") == 1)
        check("read_bit W100.04 = 0", cli.read_bit("W100.04") == 0)

        cli.write_bit("W101.03", 1)
        check("write_bit W101.03 -> PLC thay bit 3 bat",
              srv.get_bit("W", 101, 3) == 1 and srv.word("W", 101) == 0b1000)
        cli.write_bit("W101.03", 0)
        check("write_bit W101.03 = 0 -> ha bit", srv.get_bit("W", 101, 3) == 0)

        srv.set_bit("CIO", 2, 0, 1)
        check("read_bit CIO2.00 = 1", cli.read_bit("CIO2.00") == 1)
        srv.set_bit("H", 0, 15, 1)
        check("read_bit H0.15 = 1", cli.read_bit("H0.15") == 1)

        # địa chỉ WORD dùng làm tín hiệu: !=0 nghĩa là 'bật'
        srv.set_word("D", 300, 7)
        check("read_bit tren dia chi WORD (D300) -> 1 khi !=0",
              cli.read_bit("D300") == 1)
        cli.write_bit("D300", 0)
        check("write_bit tren dia chi WORD (D300) -> ghi 0", srv.word("D", 300) == 0)

        check("read_words D100 (nhieu word)",
              cli._io(lambda p: p.read_words("D100", 3)) == [1234, 0, 0])

        expect_error("read_word tren dia chi BIT bao loi",
                     lambda: cli.read_word("W100.05"), ValueError, "bit")
        expect_error("doc dia chi Mitsubishi 'M100' bao loi",
                     lambda: cli.read_bit("M100"), ValueError, "khong co vung")
        check("dia chi sai KHONG lam rot ket noi", cli.is_connected)
        check("khong bat tay lai sau loi dia chi", srv.handshakes == 1,
              "(%d)" % srv.handshakes)
    finally:
        cli.close()
        srv.stop()


def test_plc_error():
    print("\n3) PLC tra ve end code loi")
    srv = FakeOmronPlc(end_code=0x1103); srv.start()
    cli = OmronPlcClient("127.0.0.1", srv.port, timeout=2.0)
    try:
        expect_error("end code != 0 -> IOError co ma loi",
                     lambda: cli.read_word("D100"), IOError, "0x1103")
        check("loi PLC lam rot ket noi de noi lai", not cli.is_connected)
    finally:
        cli.close()
        srv.stop()


def test_reconnect():
    print("\n4) Tu ket noi lai khi mang/PLC chop tat")
    srv = FakeOmronPlc(); srv.start()
    cli = OmronPlcClient("127.0.0.1", srv.port, timeout=2.0)
    try:
        srv.set_word("D", 10, 55)
        check("doc lan dau", cli.read_word("D10") == 55)
        srv.drop_clients()                       # PLC cắt kết nối
        time.sleep(0.1)
        try:                                     # lần đọc ngay sau khi đứt: có thể lỗi
            cli.read_word("D10")
        except Exception:                        # noqa: BLE001
            pass
        check("doc lai -> tu ket noi lai OK", cli.read_word("D10") == 55)
        check("da bat tay lai", srv.handshakes >= 2, "(%d lan)" % srv.handshakes)
    finally:
        cli.close()
        srv.stop()


# ---------------------------------------------------------------------- #
#  5. Cấu hình + lựa chọn client                                          #
# ---------------------------------------------------------------------- #
def test_config():
    print("\n5) Cau hinh: chon giao thuc, tuong thich cau hinh cu")
    tmp = tempfile.mkdtemp()
    try:
        cfg = AppConfig()
        check("mac dinh van la slmp (khong doi hanh vi cu)",
              cfg.plc.protocol == "slmp")
        check("co truong fins_dest_node mac dinh 0", cfg.plc.fins_dest_node == 0)

        cfg.simulation = False
        cfg.plc.protocol = "fins"
        cfg.plc.port = 9600
        cli = make_shared_plc(cfg)
        check("protocol=fins -> OmronPlcClient", isinstance(cli, OmronPlcClient))
        check("OmronPlcClient dung port da cau hinh", cli.port == 9600)

        cfg.plc.protocol = "slmp"
        from mes_uploader.hardware.plc_client import PlcClient
        check("protocol=slmp -> PlcClient (nhu cu)",
              isinstance(make_shared_plc(cfg), PlcClient))
        cfg.plc.protocol = "modbus"
        from mes_uploader.hardware.modbus_tcp import ModbusTcpClient
        check("protocol=modbus -> ModbusTcpClient (nhu cu)",
              isinstance(make_shared_plc(cfg), ModbusTcpClient))

        # ghi / nạp lại file cấu hình
        cfg.plc.protocol = "fins"
        cfg.plc.fins_dest_node = 250
        path = os.path.join(tmp, "config.json")
        save_config(cfg, path)
        again = load_config(path)
        check("luu/nap lai giu protocol=fins", again.plc.protocol == "fins")
        check("luu/nap lai giu fins_dest_node=250", again.plc.fins_dest_node == 250)

        # config.json CŨ (chưa có các trường fins) vẫn nạp được
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"plc": {"ip": "10.0.0.9", "port": 5000, "protocol": "slmp"}}')
        old = load_config(path)
        check("config cu (khong co truong fins) van nap duoc",
              old.plc.ip == "10.0.0.9" and old.plc.fins_dest_node == 0)

        # phân biệt bit/word phải theo ĐÚNG giao thức
        mock_mi = MockPlcClient(protocol="slmp")
        mock_om = MockPlcClient(protocol="fins")
        check("Mitsubishi: M100=bit, D100=word",
              is_word_for(mock_mi, "M100") is False and is_word_for(mock_mi, "D100") is True)
        check("Omron: W100.05=bit, D100=word",
              is_word_for(mock_om, "W100.05") is False and is_word_for(mock_om, "D100") is True)
        check("Omron: W100 (khong cham) = word",
              is_word_for(mock_om, "W100") is True)
        check("client khong co is_word -> lui ve quy tac cu",
              is_word_for(object(), "M100") is False and is_word_for(object(), "D0") is True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------- #
#  6. Lưu trình 1 bên với địa chỉ kiểu Omron                              #
# ---------------------------------------------------------------------- #
HEADER = "Time,Judge,IspTime,Data01,Data02\n"


def _write_rows(path, rows):
    with open(path, "w", encoding="utf-8") as f:
        f.write(HEADER)
        for r in rows:
            f.write(",".join(str(c) for c in r) + "\n")


def test_worker_flow():
    print("\n6) Luu trinh 1 ben KHONG DOI khi dung dia chi Omron")
    tmp = tempfile.mkdtemp()
    posted = []
    original_post = mes_api.post_payload
    try:
        day = datetime.date.today().strftime("%Y%m%d")
        day_dir = os.path.join(tmp, "8X", "data", day)
        os.makedirs(day_dir)
        csv_path = os.path.join(day_dir, "CCD1_NearStack.csv")
        _write_rows(csv_path, [["09:00:00", "OK", 100, 1.5, 2.5]])

        cfg = AppConfig()
        cfg.simulation = True                    # PLC giả lập (Mock)
        cfg.plc.protocol = "fins"                # ...nhưng hiểu địa chỉ kiểu Omron
        cfg.poll_interval_ms = 20
        cfg.trigger_delay_ms = 0
        cfg.log_enabled = False
        cfg.paths.base_dir = tmp
        cfg.paths.xlsx_only = False              # dữ liệu mẫu là .csv
        cfg.api.api_8x.check_enabled = False     # bỏ bước GET kiểm tra SN
        cfg.images.enabled = False
        cfg.excel.enabled = False
        # ĐỊA CHỈ KIỂU OMRON (bit có '.', word không)
        cfg.left.trig_8x = "W100.05"
        cfg.left.done_8x = "W100.06"
        cfg.left.sn_result_reg = "D100"
        material = MaterialConfig(name="ABC", heads_8x=2)

        mes_api.post_payload = lambda *a, **k: (posted.append((a, k)) or (True, 200, "200 OK"))

        events = []
        plc = make_shared_plc(cfg)
        plc.connect()
        check("simulation + fins -> MockPlcClient hieu dia chi Omron",
              isinstance(plc, MockPlcClient) and plc.is_word("W100.05") is False)

        worker = SideWorker("left", cfg, plc, lambda t, **d: events.append((t, d)))
        worker.start()
        worker.arm(material, "8X")
        worker.submit_sn("SN-OMRON-1")

        for head in range(2):                    # 2 đầu 8X -> 2 tín hiệu PLC
            _write_rows(csv_path, [["09:00:00", "OK", 100, 1.5, 2.5]]
                        + [["09:00:%02d" % (head + 1), "OK", 100, 3.5 + head, 4.5]])
            deadline = time.time() + 3.0
            while time.time() < deadline:        # chờ worker sẵn sàng nhận trigger
                if any(t == "sn" for t, _ in events):
                    break
                time.sleep(0.02)
            worker.simulate_trigger()
            deadline = time.time() + 3.0
            while time.time() < deadline:
                done = [d for t, d in events if t == "progress"]
                if done and done[-1]["done"] == head + 1:
                    break
                time.sleep(0.02)

        deadline = time.time() + 3.0
        while time.time() < deadline and not posted:
            time.sleep(0.02)

        check("doc du 2 dau", any(t == "progress" and d["done"] == 2
                                  for t, d in events))
        check("POST len MES dung 1 lan", len(posted) == 1, "(%d)" % len(posted))
        if posted:
            payload = posted[0][0][1]
            check("payload dung SN", payload.get("sn") == "SN-OMRON-1")
            check("payload co 2 nhom gia tri (L1/L2)",
                  "L1" in payload.get("timer", "") and "L2" in payload.get("timer", ""))
        check("ghi ket qua SN ve thanh ghi word D100 = 1 (OK)",
              plc.read_word("D100") == 1, "(=%s)" % plc.read_word("D100"))
        check("bat tay xong -> trigger W100.05 duoc reset ve 0",
              plc.read_bit("W100.05") == 0)
        check("bat tay xong -> done W100.06 ha ve 0", plc.read_bit("W100.06") == 0)
        check("quay ve cho quet SN tiep theo",
              any(t == "state" and d["state"] == ST_WAIT_SCAN
                  for t, d in events[-6:]))
        check("khong co su kien loi", not any(t == "error" for t, _ in events))
        worker.stop()
    finally:
        mes_api.post_payload = original_post
        shutil.rmtree(tmp, ignore_errors=True)


def test_worker_flow_mitsubishi():
    print("\n7) Luu trinh voi dia chi Mitsubishi (khong duoc hong)")
    tmp = tempfile.mkdtemp()
    posted = []
    original_post = mes_api.post_payload
    try:
        day = datetime.date.today().strftime("%Y%m%d")
        day_dir = os.path.join(tmp, "8X", "data", day)
        os.makedirs(day_dir)
        csv_path = os.path.join(day_dir, "CCD2_NearStack.csv")
        _write_rows(csv_path, [["09:00:00", "OK", 100, 1.5, 2.5]])

        cfg = AppConfig()
        cfg.simulation = True
        cfg.poll_interval_ms = 20
        cfg.trigger_delay_ms = 0
        cfg.log_enabled = False
        cfg.paths.base_dir = tmp
        cfg.paths.xlsx_only = False
        cfg.api.api_8x.check_enabled = False
        cfg.images.enabled = False
        cfg.excel.enabled = False
        cfg.right.sn_result_reg = "D200"         # địa chỉ mặc định M200/M201
        material = MaterialConfig(name="ABC", heads_8x=1)

        mes_api.post_payload = lambda *a, **k: (posted.append((a, k)) or (True, 200, "200 OK"))
        events = []
        plc = make_shared_plc(cfg); plc.connect()
        worker = SideWorker("right", cfg, plc, lambda t, **d: events.append((t, d)))
        worker.start(); worker.arm(material, "8X"); worker.submit_sn("SN-MITSU-1")

        deadline = time.time() + 3.0
        while time.time() < deadline and not any(t == "sn" for t, _ in events):
            time.sleep(0.02)
        worker.simulate_trigger()
        deadline = time.time() + 3.0
        while time.time() < deadline and not posted:
            time.sleep(0.02)

        check("POST 1 lan (duong SLMP cu van chay)", len(posted) == 1)
        check("bit M200 duoc reset ve 0", plc.read_bit("M200") == 0)
        check("thanh ghi D200 = 1 (OK)", plc.read_word("D200") == 1)
        worker.stop()
    finally:
        mes_api.post_payload = original_post
        shutil.rmtree(tmp, ignore_errors=True)


def _wait_until(fn, timeout=4.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if fn():
            return True
        time.sleep(0.02)
    return False


def test_worker_over_real_socket():
    print("\n8) Luu trinh chay qua SOCKET FINS THAT (PLC Omron gia)")
    tmp = tempfile.mkdtemp()
    posted = []
    original_post = mes_api.post_payload
    srv = FakeOmronPlc(); srv.start()
    worker = None
    try:
        day = datetime.date.today().strftime("%Y%m%d")
        day_dir = os.path.join(tmp, "8X", "data", day)
        os.makedirs(day_dir)
        csv_path = os.path.join(day_dir, "CCD1_NearStack.csv")
        _write_rows(csv_path, [["09:00:00", "OK", 100, 1.5, 2.5]])

        cfg = AppConfig()
        cfg.simulation = False                   # PLC THẬT (qua socket)
        cfg.plc.protocol = "fins"
        cfg.plc.ip = "127.0.0.1"
        cfg.plc.port = srv.port
        cfg.plc.timeout = 2.0
        cfg.poll_interval_ms = 20
        cfg.trigger_delay_ms = 0
        cfg.log_enabled = False
        cfg.paths.base_dir = tmp
        cfg.paths.xlsx_only = False
        cfg.api.api_8x.check_enabled = False
        cfg.images.enabled = False
        cfg.excel.enabled = False
        cfg.left.trig_8x = "W100.05"
        cfg.left.done_8x = "W100.06"
        cfg.left.sn_result_reg = "D4200"
        material = MaterialConfig(name="ABC", heads_8x=2)

        mes_api.post_payload = lambda *a, **k: (posted.append(a) or (True, 200, "200 OK"))
        events = []
        plc = make_shared_plc(cfg)
        check("simulation=False + fins -> OmronPlcClient",
              isinstance(plc, OmronPlcClient))

        worker = SideWorker("left", cfg, plc, lambda t, **d: events.append((t, d)),
                            owns_plc=True)
        worker.start()
        worker.arm(material, "8X")
        worker.submit_sn("SN-SOCKET-1")

        check("worker ket noi duoc PLC qua FINS",
              _wait_until(lambda: any(t == "plc" and d.get("connected") for t, d in events)))
        check("nhan SN va chuyen sang RUNNING",
              _wait_until(lambda: any(t == "sn" for t, _ in events)))
        check("ghi ket qua kiem SN ve D4200 = 1 (OK)",
              _wait_until(lambda: srv.word("D", 4200) == 1),
              "(=%s)" % srv.word("D", 4200))

        for head in range(2):
            _write_rows(csv_path, [["09:00:00", "OK", 100, 1.5, 2.5]]
                        + [["09:00:%02d" % (head + 1), "OK", 100, 3.5 + head, 4.5]])
            # PLC bật bit trigger (sườn lên 0 -> 1)
            srv.set_bit("W", 100, 5, 1)
            ok = _wait_until(lambda: any(t == "progress" and d["done"] == head + 1
                                         for t, d in events))
            check("dau %d/2: worker doc du lieu sau tin hieu PLC" % (head + 1), ok)
            check("dau %d/2: app RESET bit trigger W100.05 ve 0" % (head + 1),
                  _wait_until(lambda: srv.get_bit("W", 100, 5) == 0))
            check("dau %d/2: bit done W100.06 duoc ha ve 0" % (head + 1),
                  srv.get_bit("W", 100, 6) == 0)
            if head == 0:                        # còn đầu nữa -> app ghi lại D4200 = 1
                check("dau 1/2: ghi lai D4200 = 1 de PLC chay dau ke tiep",
                      _wait_until(lambda: srv.word("D", 4200) == 1))

        check("POST len MES dung 1 lan sau khi du 2 dau",
              _wait_until(lambda: len(posted) == 1), "(%d)" % len(posted))
        if posted:
            payload = posted[0][1]
            check("payload dung SN", payload.get("sn") == "SN-SOCKET-1")
            check("payload gop 2 dau (L1 + L2)",
                  "L1" in payload.get("timer", "") and "L2" in payload.get("timer", ""))
        check("quay ve cho quet SN tiep theo",
              any(t == "state" and d["state"] == ST_WAIT_SCAN for t, d in events[-6:]))
        errs = [d for t, d in events if t == "error"]
        check("khong co su kien loi", not errs, errs[:1])
        # nhật ký không được đầy lỗi PLC
        plc_errs = [d["text"] for t, d in events
                    if t == "log" and "Lỗi" in d.get("text", "")]
        check("nhat ky khong co loi PLC", not plc_errs, plc_errs[:2])
    finally:
        if worker is not None:
            worker.stop()
        mes_api.post_payload = original_post
        srv.stop()
        shutil.rmtree(tmp, ignore_errors=True)


def _worker_cfg(tmp, trig, done, port):
    """Cấu hình tối thiểu chạy 1 bên với PLC Omron thật (dùng cho test lỗi)."""
    day = datetime.date.today().strftime("%Y%m%d")
    day_dir = os.path.join(tmp, "8X", "data", day)
    os.makedirs(day_dir, exist_ok=True)
    _write_rows(os.path.join(day_dir, "CCD1_NearStack.csv"),
                [["09:00:00", "OK", 100, 1.5, 2.5]])
    cfg = AppConfig()
    cfg.simulation = False
    cfg.plc.protocol = "fins"
    cfg.plc.ip = "127.0.0.1"
    cfg.plc.port = port
    cfg.plc.timeout = 0.5
    cfg.poll_interval_ms = 20
    cfg.trigger_delay_ms = 0
    cfg.log_enabled = False
    cfg.paths.base_dir = tmp
    cfg.paths.xlsx_only = False
    cfg.api.api_8x.check_enabled = False
    cfg.images.enabled = False
    cfg.excel.enabled = False
    cfg.left.trig_8x = trig
    cfg.left.done_8x = done
    cfg.left.sn_result_reg = "D4200"
    return cfg


def test_plc_offline():
    print("\n9) PLC Omron KHONG ket noi duoc -> khong sap app, khong spam log")
    tmp = tempfile.mkdtemp()
    worker = None
    try:
        # cổng 1 chắc chắn không có server FINS nào lắng nghe
        cfg = _worker_cfg(tmp, "W100.05", "W100.06", port=1)
        events = []
        worker = SideWorker("left", cfg, make_shared_plc(cfg),
                            lambda t, **d: events.append((t, d)))
        worker.start()
        worker.arm(MaterialConfig(name="ABC", heads_8x=1), "8X")
        worker.submit_sn("SN-OFFLINE")
        time.sleep(1.0)
        after_1s = len([1 for t, _ in events if t == "log"])
        time.sleep(2.0)
        after_3s = len([1 for t, _ in events if t == "log"])

        logs = [d.get("text", "") for t, d in events if t == "log"]
        check("bao 'khong ket noi duoc PLC' tren nhat ky",
              any("không kết nối được plc" in m.lower() for m in logs),
              logs[:2])
        check("bao PLC mat ket noi len giao dien",
              any(t == "plc" and d.get("connected") is False for t, d in events))
        check("worker VAN SONG (khong chet vong lap)", worker._thread.is_alive())
        # Quan trọng: nhật ký KHÔNG được phình thêm khi PLC cứ chết (ca 8 tiếng!)
        check("nhat ky KHONG phinh them sau 2 giay nua",
              after_3s == after_1s, "(%d -> %d dong)" % (after_1s, after_3s))
        dup = [m for m in logs if "Lỗi ghi PLC" in m or "Lỗi đọc PLC" in m]
        check("moi dia chi chi bao loi 1 lan (gop log)",
              len(dup) <= 2, "(%d dong: %s)" % (len(dup), dup))
    finally:
        if worker is not None:
            worker.stop()
        shutil.rmtree(tmp, ignore_errors=True)


def test_wrong_address_for_protocol():
    print("\n10) Chon Omron nhung QUEN doi dia chi (van de 'M100')")
    tmp = tempfile.mkdtemp()
    srv = FakeOmronPlc(); srv.start()
    worker = None
    try:
        cfg = _worker_cfg(tmp, "M100", "M101", port=srv.port)   # địa chỉ Mitsubishi!
        events = []
        worker = SideWorker("left", cfg, make_shared_plc(cfg),
                            lambda t, **d: events.append((t, d)))
        worker.start()
        worker.arm(MaterialConfig(name="ABC", heads_8x=1), "8X")
        worker.submit_sn("SN-BAD-ADDR")
        time.sleep(1.0)

        logs = [d.get("text", "") for t, d in events if t == "log"]
        check("nhat ky noi ro 'Omron khong co vung M'",
              any("khong co vung" in m.lower() for m in logs), logs[:3])
        check("nhat ky goi y dung D/W/H/A/CIO",
              any("d/w/h/a/cio" in m.lower() for m in logs))
        check("worker VAN SONG", worker._thread.is_alive())
        check("KHONG POST len MES khi dia chi sai",
              not any(t == "result" for t, _ in events))
        check("dia chi sai KHONG lam ket noi bi mo di mo lai lien tuc",
              srv.handshakes <= 2, "(%d lan bat tay)" % srv.handshakes)
    finally:
        if worker is not None:
            worker.stop()
        srv.stop()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    test_address()
    test_io()
    test_plc_error()
    test_reconnect()
    test_config()
    test_worker_flow()
    test_worker_flow_mitsubishi()
    test_worker_over_real_socket()
    test_plc_offline()
    test_wrong_address_for_protocol()
    print("\n" + "=" * 60)
    if _fails:
        print("THAT BAI %d muc:" % len(_fails))
        for f in _fails:
            print("  - " + f)
        raise SystemExit(1)
    print("TAT CA KIEM THU DEU DAT")
