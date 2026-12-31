import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_sessionfinish(session, exitstatus):
    """Windows'ta Qt süreç kapanırken çökebiliyor: rapor yazılınca Qt temizlenmeden çıkılır."""
    yield
    if sys.platform == "win32":
        sys.stdout.flush()
        sys.stderr.flush()
        # os._exit de DLL'leri kapatırken çökebildi (33 test geçtikten sonra "access violation"): süreç doğrudan sonlandırılır.
        import ctypes
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.TerminateProcess.argtypes = (ctypes.c_void_p, ctypes.c_uint)
        kernel.TerminateProcess(kernel.GetCurrentProcess(), int(session.exitstatus))


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    """Testler kullanıcının ayarına ve anahtar deposuna dokunmaz."""
    from kartai_brs import keystore
    monkeypatch.setattr("kartai_brs.ui.state._documents", lambda: str(tmp_path / "belgeler"))
    monkeypatch.setenv("KARTAI_BRS_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(keystore, "_keyring", lambda: None)
    monkeypatch.setattr(keystore, "_protect", lambda data: None)
    monkeypatch.setattr(keystore, "_unprotect", lambda data: None)
    monkeypatch.setattr(keystore, "_session_keys", {})


@pytest.fixture
def board_doc():
    def pins(*nets):
        return [{"pin": str(i), "net": n} for i, n in enumerate(nets, 1)]
    return {
        "meta": {"board_name": "SYNBOARD"},
        "verified_rails": [{"net": "/12V_IN", "type": "positive_supply", "nominal_voltage": 12.0},
                           {"net": "GND", "type": "ground", "nominal_voltage": 0}],
        "blocks": [
            {"block_id": "B10", "name": "Temperature Sensor", "function": "Sıcaklık ölçer", "kind": "functional", "status": "ok"},
            {"block_id": "B02", "name": "Power Generation", "function": "3V3 üretir", "kind": "power", "status": "ok"},
            {"block_id": "B03", "name": "CAN Interface", "function": "CAN hattı", "kind": "functional", "status": "failed"},
            {"block_id": "B04", "name": "Gösterge LED'leri", "function": "", "kind": "indicator", "status": "ok"}],
        "components": [
            {"refdes": "J10", "category": "connector", "mpn": None, "populated": True, "pins": pins("CAN_H", "CAN_L")},
            {"refdes": "J2", "category": "connector", "mpn": "SYN-CONN-4", "description": "CONN,4P", "populated": True,
             "pins": pins("/12V_IN", "GND", "/N$77", None)},
            {"refdes": "J3", "category": "connector", "mpn": "X", "populated": False, "pins": pins("GND")},
            {"refdes": "U1", "category": "ic", "mpn": "SYN5400RGYT-TR", "populated": True, "pins": pins("GND")},
            {"refdes": "U2", "category": "ic", "mpn": "SYN-TMP1", "populated": True, "pins": pins("GND")},
            {"refdes": "R1", "category": "passive", "mpn": "RES", "populated": True, "pins": pins("GND")}]}
