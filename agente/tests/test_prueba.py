import pytest

from arres import pases


def test_el_pase_no_se_puede_falsificar():
    pase = pases.crear("panel", 60, restaurante="rest-123")
    assert pases.leer("panel", pase)["restaurante"] == "rest-123"
    otro = pases.crear("panel", 60, restaurante="rest-999")
    mezcla = otro.split(".")[0] + "." + pase.split(".")[1]  # datos de uno, firma de otro
    assert pases.leer("panel", mezcla) is None


@pytest.mark.parametrize("malo", [None, "", ".", "basura", "bása.ñ"])
def test_basura_no_entra(malo):
    assert pases.leer("panel", malo) is None


def test_vence_y_sirve_solo_para_lo_suyo():
    assert pases.leer("panel", pases.crear("panel", 0, restaurante="r")) is None
    assert pases.leer("llamada", pases.crear("panel", 60, restaurante="r")) is None
