"""Pressure altitude from the ICAO standard atmosphere.

Pressure altitude depends only on absolute pressure. Up to 11 km the
temperature falls at a constant rate. From 11 km to 20 km the temperature
is constant, which is the layer the ops guide calls out above 36,000 ft.
"""

from __future__ import annotations

import math

P0_PA = 101325.0
T0_K = 288.15
LAPSE_K_PER_M = 0.0065
G_M_PER_S2 = 9.80665
R_SPECIFIC = 287.05287
M_PER_FT = 0.3048
TROPOPAUSE_M = 11_000.0
STRATOSPHERE_TOP_M = 20_000.0

_EXPONENT = G_M_PER_S2 / (R_SPECIFIC * LAPSE_K_PER_M)
_TROPOPAUSE_K = T0_K - LAPSE_K_PER_M * TROPOPAUSE_M
_P_TROPOPAUSE_PA = P0_PA * (_TROPOPAUSE_K / T0_K) ** _EXPONENT

PA_PER_INHG = 3386.389
PA_PER_MBAR = 100.0
PA_PER_PSI = 6894.757293168
PA_PER_PSF = PA_PER_PSI / 144.0

TROPOPAUSE_FT = TROPOPAUSE_M / M_PER_FT
STRATOSPHERE_TOP_FT = STRATOSPHERE_TOP_M / M_PER_FT


class AtmosphereError(ValueError):
    """The pressure or altitude is outside the model used here."""


def altitude_ft_to_pressure_pa(altitude_ft: float) -> float:
    """Absolute pressure, in pascals, at a pressure altitude in feet."""
    height_m = altitude_ft * M_PER_FT
    if height_m < -1_000.0:
        raise AtmosphereError("Pressure altitude is below -3,281 ft.")
    if height_m <= TROPOPAUSE_M:
        temperature = T0_K - LAPSE_K_PER_M * height_m
        return P0_PA * (temperature / T0_K) ** _EXPONENT
    if height_m <= STRATOSPHERE_TOP_M:
        scale = (R_SPECIFIC * _TROPOPAUSE_K) / G_M_PER_S2
        return _P_TROPOPAUSE_PA * math.exp(-(height_m - TROPOPAUSE_M) / scale)
    raise AtmosphereError("Pressure altitude is above 65,617 ft.")


def pressure_pa_to_altitude_ft(pressure_pa: float) -> float:
    """Pressure altitude, in feet, for an absolute pressure in pascals."""
    if pressure_pa <= 0:
        raise AtmosphereError("Pressure must be positive.")
    if pressure_pa >= _P_TROPOPAUSE_PA:
        ratio = (pressure_pa / P0_PA) ** (1.0 / _EXPONENT)
        height_m = (T0_K / LAPSE_K_PER_M) * (1.0 - ratio)
        if height_m < -1_000.0:
            raise AtmosphereError("Pressure is above the model.")
        return height_m / M_PER_FT
    scale = (R_SPECIFIC * _TROPOPAUSE_K) / G_M_PER_S2
    height_m = TROPOPAUSE_M + scale * math.log(_P_TROPOPAUSE_PA / pressure_pa)
    if height_m > STRATOSPHERE_TOP_M + 0.01:
        raise AtmosphereError("Pressure is below the model (above 65,617 ft).")
    return height_m / M_PER_FT


def inhg_to_pa(inhg: float) -> float:
    return inhg * PA_PER_INHG


def pa_to_inhg(pascals: float) -> float:
    return pascals / PA_PER_INHG


def mbar_to_pa(mbar: float) -> float:
    return mbar * PA_PER_MBAR


def pa_to_mbar(pascals: float) -> float:
    return pascals / PA_PER_MBAR
