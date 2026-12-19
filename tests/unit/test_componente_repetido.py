"""Componente que repite el producto en el ticket (pedido de Jorge,
2026-12-17): "1x ½ Lb Costilla" no lleva debajo "1 1/2 Lb Costilla". Solo
se omite al imprimir; la receta y el inventario no cambian."""

import pytest

from foodops.domain.impresion import clave_nombre, repite_el_producto


@pytest.mark.parametrize("a, b", [
    ("½ Lb Costilla", "1/2 Lb Costilla"),
    ("1/2 lb. costilla", "½ Lb Costilla"),
    ("Costilla 1 Lb", "1 Lb Costilla"),
    ("Coditos", "coditos"),
    ("Jalapeño", "Jalapeno"),
    ("¼ Pollo", "1/4  Pollo"),
    # Orden 173447 de Centro (2026-12-19): "de" y "del" no cuentan.
    ("1/2 de Pollo", "1/2 Pollo"),
    ("½ de Pollo", "1/2 Pollo"),
    ("Pechuga del Pollo", "Pechuga Pollo"),
    ("1/2 DE Pollo", "1/2 Pollo"),
])
def test_mismo_nombre(a, b):
    assert clave_nombre(a) == clave_nombre(b)


@pytest.mark.parametrize("a, b", [
    ("Arroz con verdura", "Arroz"),
    ("1 1/2 Lb Costilla", "1/2 Lb Costilla"),
    ("½ Lb Costilla", "1 Lb Costilla"),
    ("Combo Familiar", "Pollo Entero"),
    ("Arroz sin verdura", "Arroz"),
    ("1/2 de Pollo", "1/4 Pollo"),
    # "de" solo se quita como palabra suelta.
    ("Delicia", "Licia"),
    ("Pollo dorado", "Pollo orado"),
])
def test_nombre_distinto(a, b):
    assert clave_nombre(a) != clave_nombre(b)


def test_solo_con_una_unidad_por_cada_una_vendida():
    clave = clave_nombre("½ Lb Costilla")
    assert repite_el_producto("1/2 Lb Costilla", 1, clave)
    assert repite_el_producto("1/2 Lb Costilla", 1.0, clave)
    # Dos por unidad ya no es "el mismo producto": se imprime.
    assert not repite_el_producto("1/2 Lb Costilla", 2, clave)
    assert not repite_el_producto("Chirmol", 1, clave)


def test_combo_de_medio_pollo_no_repite_su_pollo():
    """Ticket de la orden 173447: "1x 1/2 de Pollo" llevaba debajo
    "1 1/2 Pollo"."""
    clave = clave_nombre("1/2 de Pollo")
    assert repite_el_producto("1/2 Pollo", 1, clave)
    assert not repite_el_producto("Chirmol", 1, clave)
    assert not repite_el_producto("Rusa", 1, clave)
