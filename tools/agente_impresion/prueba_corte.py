"""Ticket de prueba para comprobar físicamente el corte de papel.

Arma el ticket con la misma función que usa el agente (escpos.ticket) y lo
envía con la misma clase (agente.ImpresoraTCP). No usa backend, token ni
base de datos. El ticket termina con avance de 4 líneas (ESC d 4) y corte
total (GS V 0).

Uso, en una CONSOLA, desde la carpeta tools\\:

    python -m agente_impresion.prueba_corte --ip <IP_IMPRESORA> --mostrar
    python -m agente_impresion.prueba_corte --ip <IP_IMPRESORA>
    python -m agente_impresion.prueba_corte --ip <IP_IMPRESORA> --sin-corte
    python -m agente_impresion.prueba_corte --ip <IP_IMPRESORA> --vuelto
    python -m agente_impresion.prueba_corte --ip <IP_IMPRESORA> --unico

--vuelto imprime un ticket de vuelto de ejemplo (escpos.ticket_vuelto, el
mismo del agente): orden, cliente, total Q60.00, recibido Q100.00 y
"VUELTO: Q40.00". Es la prueba en papel previa al backend 019.

--unico imprime el ticket único de una orden con vuelto (2026-12-13): el
detalle de la orden como la tarjeta de Cocina (Combo Familiar con sus
componentes) y "VUELTO: Q5.00" al final, en un solo papel. Es el que sale
al confirmar una entrega de efectivo.

--mostrar no imprime: muestra los bytes finales que enviaría.
--sin-corte imprime el mismo ticket sin avance ni corte, como control: si
ese sale pegado al rollo y el normal sale cortado, el corte lo hace el
comando del ticket.

Si el ticket no corta, pruebe los comandos de corte uno por uno:

    python -m agente_impresion.prueba_corte --variantes
    python -m agente_impresion.prueba_corte --ip <IP_IMPRESORA> --variante A

Cada variante imprime unas líneas con su letra y el comando, y luego el
comando de corte. Anote cuál corta y cuánto papel avanza.

No abre el cajón: nunca envía el pulso ESC p.
"""
import argparse
import os
import sys
from datetime import datetime

from . import escpos
from .agente import ImpresoraTCP

FIN_ESPERADO = escpos.ALIMENTAR_ANTES_CORTE + escpos.CORTE_TOTAL

AVANCE_4 = bytes([0x1B, 0x64, 0x04])  # ESC d 4
# Letra -> (descripción, bytes del final). Las de GS V 65/66 avanzan solas
# hasta la cuchilla; a las demás se les antepone ESC d 4.
VARIANTES = {
    "A": ("ESC d 4 + GS V 0 (corte total, actual)", AVANCE_4 + bytes([0x1D, 0x56, 0x00])),
    "B": ("ESC d 4 + GS V 1 (corte parcial)", AVANCE_4 + bytes([0x1D, 0x56, 0x01])),
    "C": ("ESC d 4 + GS V 48 (corte total, '0' ASCII)", AVANCE_4 + bytes([0x1D, 0x56, 0x30])),
    "D": ("ESC d 4 + GS V 49 (corte parcial, '1' ASCII)", AVANCE_4 + bytes([0x1D, 0x56, 0x31])),
    "E": ("GS V 65 0 (avanza a cuchilla + corte total)", bytes([0x1D, 0x56, 0x41, 0x00])),
    "F": ("GS V 66 0 (avanza a cuchilla + corte parcial)", bytes([0x1D, 0x56, 0x42, 0x00])),
    "G": ("ESC d 4 + ESC i (corte total, antiguo)", AVANCE_4 + bytes([0x1B, 0x69])),
    "H": ("ESC d 4 + ESC m (corte parcial, antiguo)", AVANCE_4 + bytes([0x1B, 0x6D])),
}


def datos_variante(letra: str) -> bytes:
    desc, fin = VARIANTES[letra]
    cuerpo = (
        f"=== VARIANTE {letra} ===\n{desc}\nBytes: {fin.hex(' ').upper()}\n"
        "Linea 1\nLinea 2\nLinea 3 (debe quedar arriba del corte)\n"
    ).encode("ascii")
    return escpos.INICIALIZAR + cuerpo + fin


def payload_de_prueba() -> dict:
    return {
        "orden": {
            "numero_orden": "PRUEBA-CORTE",
            "punto_nombre": "Prueba de corte",
            "created_at": datetime.utcnow().isoformat(),
            "cliente_nombre": "Prueba de corte",
            "es_domicilio": False,
            "tomada_por_nombre": "Prueba",
            "items": [{"cantidad": 1, "producto": "Ticket de prueba", "precio_unitario": 0}],
            "total": 0,
            "metodo_pago": "tarjeta",
        }
    }


def payload_vuelto_de_prueba() -> dict:
    return {
        "version": 1,
        "vuelto": {
            "numero_orden": "PRUEBA-VUELTO",
            "cliente_nombre": "Prueba de vuelto",
            "punto_nombre": "Prueba de vuelto",
            "vendedor_nombre": "Prueba",
            "total": 60,
            "recibido": 100,
            "vuelto": 40,
            "reimpresion": False,
            "creado_at": datetime.utcnow().isoformat(),
        },
    }


def payload_unico_de_prueba() -> dict:
    componentes = ["Pollo Entero", "Chirmol Rojo", "Jalapeño", "Cebollín", "7UP 1.75L",
                   "Arroz con Verduras", "Frijoles Colorado"]
    return {
        "version": 1,
        "orden": {
            "numero_orden": "PRUEBA-UNICO",
            "punto_nombre": "Prueba ticket único",
            "created_at": datetime.utcnow().isoformat(),
            "cliente_nombre": "Prueba ticket único",
            "es_domicilio": False,
            "tomada_por_nombre": "Prueba",
            "items": [{
                "cantidad": 1, "precio_unitario": 95, "tipo": "producto",
                "producto": "Combo Familiar (7UP 1.75L, Arroz con Verduras (porción), Frijoles Colorado (porción))",
                "producto_base": "Combo Familiar",
                "componentes": [{"nombre": n, "cantidad": "1"} for n in componentes],
            }],
            "total": 95,
            "metodo_pago": "efectivo",
            "monto_recibido": 100,
            "vuelto_entregado": 5,
            "notas_especiales": "Prueba",
        },
        "vuelto": {"numero_orden": "PRUEBA-UNICO", "total": 95, "recibido": 100, "vuelto": 5,
                   "reimpresion": False, "creado_at": datetime.utcnow().isoformat()},
    }


def datos_de_prueba(sin_corte: bool = False, vuelto: bool = False, unico: bool = False) -> bytes:
    if unico:
        # Mismo camino que el agente: un ticket_vuelto que trae la orden.
        datos = escpos.ticket_vuelto(payload_unico_de_prueba())
    elif vuelto:
        datos = escpos.ticket_vuelto(payload_vuelto_de_prueba())
    else:
        datos = escpos.ticket(payload_de_prueba())
    if sin_corte:
        assert datos.endswith(FIN_ESPERADO)
        datos = datos[: -len(FIN_ESPERADO)]
    return datos


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Ticket de prueba para comprobar el corte de papel.")
    p.add_argument("--ip", default=os.environ.get("FOODOPS_IMPRESORA_IP"),
                   help="IP de la impresora (default: FOODOPS_IMPRESORA_IP)")
    p.add_argument("--puerto", type=int,
                   default=int(os.environ.get("FOODOPS_IMPRESORA_PUERTO", "9100")))
    p.add_argument("--mostrar", action="store_true", help="No imprime: muestra los bytes finales")
    p.add_argument("--sin-corte", action="store_true",
                   help="Control: el mismo ticket sin avance ni corte")
    p.add_argument("--variante", type=str.upper, choices=sorted(VARIANTES),
                   help="Imprime solo esa variante de comando de corte")
    p.add_argument("--variantes", action="store_true", help="Lista las variantes y sale")
    p.add_argument("--vuelto", action="store_true", help="Ticket de vuelto de ejemplo (migración 019)")
    p.add_argument("--unico", action="store_true",
                   help="Ticket único de ejemplo: detalle de la orden y vuelto en un papel")
    a = p.parse_args(argv)

    if a.variantes:
        for letra, (desc, fin) in VARIANTES.items():
            print(f"{letra}: {desc}  [{fin.hex(' ').upper()}]")
        return 0
    if a.variante:
        datos = datos_variante(a.variante)
    else:
        datos = datos_de_prueba(a.sin_corte, a.vuelto, a.unico)
    print(f"Bytes finales: {datos[-6:].hex(' ').upper()}")
    if not a.sin_corte and not a.variante:
        print(f"Esperado:      {FIN_ESPERADO.hex(' ').upper()} (ESC d 4 + GS V 0)")
    if a.mostrar:
        return 0
    if not a.ip:
        print("Falta la IP: use --ip o FOODOPS_IMPRESORA_IP", file=sys.stderr)
        return 2
    ImpresoraTCP(a.ip, a.puerto, timeout=5).enviar(datos)
    print(f"Enviados {len(datos)} bytes a {a.ip}:{a.puerto}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
