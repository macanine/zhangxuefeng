import contextlib
import io
import unittest
from unittest.mock import patch

import run
from util.coordinates import gcj02_to_wgs84

POINTS = [{"lat": 30.3, "lng": 120.08}, {"lat": 30.301, "lng": 120.08}, {"lat": 30.301, "lng": 120.081}]


class ExecutionTests(unittest.TestCase):
    def test_pace_is_required_finite_and_seconds_valid(self):
        for pace in (None, "", "nan", "inf", 0, -1, True, "4:60"):
            with self.assertRaises(ValueError, msg=repr(pace)):
                run.parse_pace(pace)
        self.assertEqual(run.parse_pace("4:25"), 265)

    def test_repeated_segment_does_not_stop_resampling(self):
        points = run.resample_constant_speed([POINTS[0], *POINTS], 5, 1)
        self.assertGreater(len({(p["lat"], p["lng"]) for p in points}), 3)

    def test_sampling_budget_rejects_unbounded_work(self):
        with self.assertRaises(ValueError):
            run.build_lap(POINTS, 0.00001, dt=0.01, fit_curve=False)
        with self.assertRaises(ValueError):
            run.build_lap(POINTS, 4, dt=0.000001)

    def test_device_receives_wgs84_directly(self):
        with (patch.object(run, "build_lap", return_value=POINTS), patch.object(run.location, "set_location") as send,
              patch.object(run.time, "sleep"), contextlib.redirect_stdout(io.StringIO())):
            run.run1(object(), POINTS, v=4, dt=0.01)
        self.assertEqual(send.call_count, 3)
        for call, source in zip(send.call_args_list, POINTS):
            self.assertEqual(call.kwargs, gcj02_to_wgs84(source))

    def test_config_refresh_changes_next_lap(self):
        values = {}
        versions = iter(({"pace": "4:00", "dt": 0.01, "lap_jitter_s": 0},
                         {"pace": "4:00", "dt": 0.01, "lap_jitter_s": 0},
                         {"pace": "5:00", "dt": 0.02, "lap_jitter_s": 0}))
        def refresh():
            try:
                values.update(next(versions))
            except StopIteration:
                raise KeyboardInterrupt()
        with (patch.object(run, "_refresh_cfg", side_effect=refresh), patch.object(run, "_cfg", side_effect=lambda k, d: values.get(k, d)),
              patch.object(run, "run1", return_value=(100, 10)) as lap, contextlib.redirect_stdout(io.StringIO())):
            with self.assertRaises(KeyboardInterrupt):
                run.run(object(), POINTS)
        self.assertEqual(lap.call_count, 2)
        self.assertAlmostEqual(lap.call_args_list[0].args[2], 1000 / 240)
        self.assertAlmostEqual(lap.call_args_list[1].args[2], 1000 / 300)
        self.assertEqual(lap.call_args_list[0].kwargs["dt"], 0.01)
        self.assertEqual(lap.call_args_list[1].kwargs["dt"], 0.02)


if __name__ == "__main__":
    unittest.main()
