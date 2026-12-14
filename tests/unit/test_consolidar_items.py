"""consolidar_items(): productos repetidos en una sola línea del ticket
(pedido de Centro, 2026-12-14). Sin base de datos."""
from foodops.domain.impresion import consolidar_items


def _combo(producto, cantidad, componentes, precio=95.0, **extra):
    return {"producto": producto, "producto_base": "Combo Familiar", "cantidad": cantidad,
            "precio_unitario": precio, "subtotal": precio * cantidad, "tipo": "producto",
            "especiales": None, "componentes": componentes, **extra}


def test_mismo_combo_y_misma_eleccion_tambien_se_junta():
    a = _combo("Combo Familiar (Pepsi)", 1, [{"nombre": "Pepsi", "cantidad": "1"}])
    b = _combo("Combo Familiar (Pepsi)", 1, [{"nombre": "Pepsi", "cantidad": "1"}])
    (unico,) = consolidar_items([a, b])
    assert unico["producto"] == "Combo Familiar (Pepsi)", "misma elección: conserva el nombre completo"
    assert unico["cantidad"] == 2 and unico["subtotal"] == 190.0
    assert unico["componentes"] == [{"nombre": "Pepsi", "cantidad": "2"}]


def test_cantidades_con_decimales():
    a = _combo("Combo Familiar (Chirmol)", 1, [{"nombre": "Chirmol", "cantidad": "0.5"}])
    b = _combo("Combo Familiar (Chirmol)", 2, [{"nombre": "Chirmol", "cantidad": "1"}])
    (unico,) = consolidar_items([a, b])
    assert unico["componentes"] == [{"nombre": "Chirmol", "cantidad": "1.5"}]


def test_precio_distinto_o_especiales_no_se_juntan():
    a = _combo("Combo Familiar", 1, [])
    b = _combo("Combo Familiar", 1, [], precio=90.0)
    c = _combo("Combo Familiar", 1, [], especiales="sin chirmol")
    assert len(consolidar_items([a, b, c])) == 3


def test_sin_menu_solo_se_junta_el_mismo_nombre():
    a = {"producto": "Viejo (x)", "cantidad": 1, "precio_unitario": 10.0, "subtotal": 10.0, "tipo": "producto"}
    b = {"producto": "Viejo (y)", "cantidad": 1, "precio_unitario": 10.0, "subtotal": 10.0, "tipo": "producto"}
    c = dict(a)
    juntos = consolidar_items([a, b, c])
    assert [(i["producto"], i["cantidad"]) for i in juntos] == [("Viejo (x)", 2), ("Viejo (y)", 1)]
    assert "componentes" not in juntos[0]


def test_el_cargo_de_entrega_no_se_junta_y_no_cambia_la_entrada():
    cargo = {"producto": "Cargo de entrega", "cantidad": 1, "precio_unitario": 10.0, "subtotal": 10.0, "tipo": "entrega"}
    a = _combo("Combo Familiar (Pepsi)", 1, [{"nombre": "Pepsi", "cantidad": "1"}])
    b = _combo("Combo Familiar (Mirinda)", 1, [{"nombre": "Mirinda", "cantidad": "1"}])
    juntos = consolidar_items([a, cargo, dict(cargo), b])
    assert [i["producto"] for i in juntos] == ["Combo Familiar", "Cargo de entrega", "Cargo de entrega"]
    assert a["cantidad"] == 1 and a["componentes"] == [{"nombre": "Pepsi", "cantidad": "1"}]
