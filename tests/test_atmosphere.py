import unittest

from eid.atmosphere import (
    AtmosphereError,
    altitude_ft_to_pressure_pa,
    inhg_to_pa,
    pa_to_inhg,
    pressure_pa_to_altitude_ft,
)

# Standard-atmosphere pressure altitude table, inches of mercury.
PUBLISHED_INHG = {
    0: 29.9213,
    5_000: 24.8959,
    10_000: 20.5770,
    18_000: 14.9421,
    25_000: 11.1035,
    36_089: 6.6832,
    40_000: 5.5380,
}


class AtmosphereTests(unittest.TestCase):
    def test_published_altitudes(self):
        for altitude_ft, inhg in PUBLISHED_INHG.items():
            pressure = altitude_ft_to_pressure_pa(altitude_ft)
            self.assertAlmostEqual(pa_to_inhg(pressure), inhg, delta=0.001)
            self.assertAlmostEqual(pressure_pa_to_altitude_ft(pressure), altitude_ft, delta=0.05)
            self.assertAlmostEqual(
                pressure_pa_to_altitude_ft(inhg_to_pa(inhg)),
                altitude_ft,
                delta=2.0,
            )

    def test_round_trip_across_the_tropopause(self):
        for altitude_ft in (0, 5_000, 10_000, 18_000, 25_000, 36_089.24, 40_000, 65_000):
            pressure = altitude_ft_to_pressure_pa(altitude_ft)
            self.assertAlmostEqual(pressure_pa_to_altitude_ft(pressure), altitude_ft, delta=0.05)

    def test_forty_thousand_is_above_the_lapse_layer(self):
        # Extending the troposphere lapse past 36,089 ft does not match 40,000 ft.
        lapse_only = 145442.16 * (1 - (5.5380 / 29.9213) ** 0.1902632)
        self.assertGreater(abs(lapse_only - 40_000), 50)
        self.assertAlmostEqual(pressure_pa_to_altitude_ft(inhg_to_pa(5.5380)), 40_000, delta=2.0)

    def test_limits(self):
        with self.assertRaises(AtmosphereError):
            altitude_ft_to_pressure_pa(70_000)
        with self.assertRaises(AtmosphereError):
            pressure_pa_to_altitude_ft(0)
        with self.assertRaises(AtmosphereError):
            pressure_pa_to_altitude_ft(-1)


if __name__ == "__main__":
    unittest.main()
